"""Replay frozen selection and partial-profit recipes in independent dated quarters."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import datetime as dt
import json
import math
from pathlib import Path
import statistics
import sys

OUT=Path(__file__).resolve().parent
SPEC=json.loads((OUT/'spec.json').read_text())


def apply_events(market, rows, facts):
    # Multiple different securities can be suspended on the same session.
    for fact in facts.get('halts',[]):
        d,c=fact['date'],fact['code']
        if d not in rows or c in rows[d]:continue
        before=market.daily(fact['prior_day'],{c}).get(c)
        if before is None:continue
        rows[d][c]={**before,'open':0.,'high':0.,'low':0.,'volume':0.,'preclose':before['close'],'tradable':False}
    dividends={};multipliers={};dates=sorted(rows);indexes={d:i for i,d in enumerate(dates)}
    for event in facts.get('dividends',[]):
        d,c=event['date'],event['code']
        if d not in indexes or not indexes[d]:continue
        before=rows[dates[indexes[d]-1]].get(c);after=rows[d].get(c)
        multiplier=event.get('stock_multiplier',1.)
        if before and after and abs((before['close']-event['price_adjustment'])/multiplier-after['preclose'])<=.011:
            dividends[d,c]=event['cash_per_share']
            if multiplier!=1.:multipliers[d,c]=multiplier
    return dividends,multipliers


def exclude_gap(recs, rows, factors, *, exact):
    kept=[];rejected=0
    for rec in recs:
        factor=factors.get(rec['id'])
        if rec.get('publication_too_late') or (exact and not rec.get('explicit_publication')) or not factor or factor['weight'] is None:
            kept.append(rec);continue
        row=rows[rec['target_session']].get(rec['code'])
        if row is None:raise ValueError(f"{rec['target_session']} {rec['code']}: opening data missing")
        if row['tradable'] and row['open']/row['preclose']-1>factor['atr_r']/2:
            rejected+=1;continue
        kept.append(rec)
    return kept,rejected


def metrics(result):
    closed=result['closed_positions'];opening=result['open_positions'];win=[p for p in closed if p['total_net_pnl']>0];loss=[p for p in closed if p['total_net_pnl']<0]
    average=lambda a:statistics.mean(a) if a else None
    return dict(status='complete',return_pct=result['portfolio_return_pct'],drawdown_pct=result['metrics']['max_drawdown_pct'],assets=result['total_assets'],
        closed=len(closed),wins=len(win),filled=len(closed)+len(opening),open=len(opening),mean_closed_pct=average([p['total_net_return_pct'] for p in closed]),
        mean_win_pct=average([p['total_net_return_pct'] for p in win]),mean_loss_pct=average([p['total_net_return_pct'] for p in loss]),
        gross_win=sum(p['total_net_pnl'] for p in win),gross_loss=-sum(p['total_net_pnl'] for p in loss),
        exposure_pct=average([100*e['market_value']/e['equity'] for e in result['equity']]),fees=result['fees'],
        partial_fills=sum(bool(p.get('partial_done')) for p in closed+opening),partial_unavailable=sum(bool(p.get('partial_unavailable')) for p in closed+opening),
        exit_reasons=dict(Counter(p['sales'][-1]['reason'] for p in closed)),skips=dict(Counter(p['reason'] for p in result['unfilled_recommendations'])))


def assert_account(result, engine):
    positions=result['closed_positions']+result['open_positions']
    for p in positions:
        net=engine._money(p['proceeds']+p['market_value']-p['outlay'])
        assert abs(net-p['total_net_pnl'])<.005
        assert p['remaining']>=0 and p['initial_quantity']+p.get('corporate_bonus_quantity',0)==p['sold']+p['remaining']
        assert len(p['sales'])<=2
        assert all(s['date']>p['entry_date'] for s in p['sales'])
        assert sum(s['quantity'] for s in p['sales'])==p['sold']
    assert abs(sum(p['total_net_pnl'] for p in positions)+result['initial_capital']-result['total_assets'])<.011
    assert all(e['cash']>=0 and len(e['held_codes'])<=5 and abs(e['equity']-e['cash']-e['market_value'])<.011 for e in result['equity'])


def replay(engine, rows, recommendations, folds, sample, risks, dividends, multipliers, tax, *, exact=False):
    windows=[];positions=[];raw_features=engine.features
    for fold,begin,end,phase in folds:
        sessions=[d for d in sorted(rows) if begin<=d<=end]
        if not sessions:continue
        local={d:v for d,v in rows.items() if d<=sessions[-1]}
        selected={k:[r for r in v if (begin<=r['signal_date'] or sample.startswith('formal')) and sessions[0]<=r['target_session']<=sessions[-1]] for k,v in recommendations.items()}
        caches={k:raw_features(local,v,as_of=sessions[-1]) for k,v in selected.items()}
        known=[r for r in risks if sessions[0]<=r['execution_day']<=sessions[-1]]
        for sizing in SPEC['sizing']:
            for arm in SPEC['arms']:
                recs=selected[arm['selector']];ma,factors=caches[arm['selector']]
                item=dict(sample=sample,fold=fold,phase=phase,start=sessions[0],end=sessions[-1],sizing=sizing,arm=arm['id'],signals=len(recs))
                try:
                    kept,rejected=exclude_gap(recs,local,factors,exact=exact) if arm.get('gap') else (recs,0)
                    engine.features=lambda _rows,rs,*,as_of:(ma,{r['id']:deepcopy(factors[r['id']]) for r in rs if r['id'] in factors})
                    fraction={'base':None,'partial25':.25,'partial50':.5}[arm['exit']]
                    result=engine.simulate_v4(local,kept,as_of=sessions[-1],start=sessions[0],risk_events=known,exact_publication=exact,
                        verified_dividends=dividends,dividend_tax=tax,verified_stock_multipliers=multipliers,
                        research_fixed_weight=.1 if sizing=='fixed10' else None,research_partial_fraction=fraction)
                    assert_account(result,engine)
                    item.update(metrics(result),gap_rejected=rejected,signals_after_gap=len(kept))
                    positions.extend({'sample':sample,'fold':fold,'phase':phase,'sizing':sizing,'arm':arm['id'],'position':p} for p in result['closed_positions']+result['open_positions'])
                except (ValueError,KeyError) as exc:
                    item.update(status='incomplete',detail=str(exc))
                finally:engine.features=raw_features
                windows.append(item)
                print(sample,fold,sizing,arm['id'],item['status'],item.get('return_pct'),item.get('wins'),item.get('closed'),item.get('detail',''),flush=True)
    return windows,positions


def aggregate(windows):
    result=[]
    samples=sorted({r['sample'] for r in windows})
    for sample in samples:
        for sizing in SPEC['sizing']:
            for arm in SPEC['arms']:
                for phase in ('development','evaluation','all','short_tail','supplementary'):
                    members=[v for v in windows if v['sample']==sample and v['sizing']==sizing and v['arm']==arm['id'] and (v['phase']==phase or phase=='all' and v['phase'] in ('development','evaluation'))]
                    if not members:continue
                    complete=[v for v in members if v['status']=='complete'];n=len(complete);closed=sum(v['closed'] for v in complete);wins=sum(v['wins'] for v in complete)
                    result.append(dict(sample=sample,sizing=sizing,arm=arm['id'],phase=phase,windows=len(members),complete=n,positive=sum(v['return_pct']>0 for v in complete),
                        mean_return_pct=statistics.mean(v['return_pct'] for v in complete) if n else None,
                        worst_drawdown_pct=min((v['drawdown_pct'] for v in complete),default=None),closed=closed,wins=wins,win_rate_pct=100*wins/closed if closed else None,
                        filled=sum(v['filled'] for v in complete),open=sum(v['open'] for v in complete),signals=sum(v['signals'] for v in complete),
                        mean_exposure_pct=statistics.mean(v['exposure_pct'] for v in complete) if n else None,
                        profit_factor=sum(v['gross_win'] for v in complete)/sum(v['gross_loss'] for v in complete) if any(v['gross_loss'] for v in complete) else None,
                        partial_fills=sum(v['partial_fills'] for v in complete),partial_unavailable=sum(v['partial_unavailable'] for v in complete),
                        chain_return_pct=100*(math.prod(1+v['return_pct']/100 for v in complete)-1) if n==len(members) else None))
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-dir',type=Path,default=OUT.parent/'v4-forward-validation')
    parser.add_argument('--prior-research-dir',type=Path,default=OUT.parent/'v4-entry-exit-2026-12-22')
    parser.add_argument('--sample',choices=['expanded','strict130','all'],default='all')
    args=parser.parse_args();base=args.baseline_dir.resolve();sys.path.insert(0,str(base))
    import scan_rolling as original
    import partial_engine as engine
    samples=['expanded','strict130'] if args.sample=='all' else [args.sample]
    scans={s:json.loads((OUT/f'{s}-scan-local.json').read_text()) for s in samples}
    assert all(x['baseline_matches_archived'] for x in scans.values())
    codes={r['code'] for d in scans.values() for rs in d['recommendations'].values() for r in rs}
    facts=json.loads((base/'verified-events.json').read_text())
    for path in [args.prior_research_dir/'additional-verified-events.json',OUT/'additional-verified-events.json']:
        if path.exists():
            extra=json.loads(path.read_text())
            for k in ('halts','dividends','risk_events'):facts[k]+=extra.get(k,[])
    market=original.Market();rows={d:market.daily(d,codes) for d in market.dates if d<='2026-04-24'}
    dividends,multipliers=apply_events(market,rows,facts)
    folds=[(f,f,(dt.date.fromisoformat(original.shift_month(f,3))-dt.timedelta(days=1)).isoformat(),'development' if f in SPEC['development'] else 'evaluation') for f in SPEC['development']+SPEC['evaluation']]
    folds.append(('2026-04-tail',*SPEC['short_tail'],'short_tail'))
    windows=[];positions=[]
    for sample in samples:
        out,pos=replay(engine,rows,scans[sample]['recommendations'],folds,sample,facts['risk_events'],dividends,multipliers,original.dividend_tax)
        windows+=out;positions+=pos
    name='results' if args.sample=='all' else 'results-'+args.sample
    (OUT/f'{name}.json').write_text(json.dumps(dict(spec=SPEC,windows=windows,aggregate=aggregate(windows)),ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    (OUT/f'{name}-positions-local.json').write_text(json.dumps(positions,ensure_ascii=False,indent=2,allow_nan=False)+'\n')


if __name__=='__main__':main()
