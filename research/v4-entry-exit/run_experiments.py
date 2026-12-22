"""Research-only entry and exit comparisons using the fourth-version execution engine.

Usage: PYTHONPATH=src python run_experiments.py --baseline-dir /path/to/v4-forward-validation
The prior historical research directory must contain its prepared local data and signals.
The engine is loaded into an isolated module instance. Stable strategy functions are untouched.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import importlib.util
import json
import math
from pathlib import Path
import statistics
import sys

OUT = Path(__file__).resolve().parent
SPEC = json.loads((OUT/'spec.json').read_text())


def load_engine(base):
    # The published prior research has an equivalent engine with public package imports.
    public = base/'v4_research.py'
    if public.exists():
        path, name = public, '_v4_experiment_engine'
    else:
        from a_share_phase_analyzer import leader_v4
        path, name = Path(leader_v4.__file__), 'a_share_phase_analyzer._v4_experiment_engine'
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def select_entries(recommendations, rows, factors, policy, as_of, risks, *, exact_publication=False):
    """No backfill: either veto an existing opening or fix exactly one later opening."""
    if policy == 'base':
        return list(recommendations), Counter()
    dates = sorted(rows)
    next_day = dict(zip(dates, dates[1:]))
    kept, rejected = [], Counter()
    for rec in recommendations:
        code = rec['code']
        target = rec['target_session']
        factor = factors.get(rec['id'])
        if (rec.get('publication_too_late') or (exact_publication and not rec.get('explicit_publication'))
                or factor is None or factor['weight'] is None):
            kept.append(rec)  # retain baseline rejection and its reason
            continue
        one_atr = factor['atr_r']/2
        if policy == 'extension':
            if factor['distance_to_ma17'] > 3*one_atr:
                rejected['signal_extended_gt_3ATR'] += 1
                continue
        else:
            row = rows[target].get(code)
            if row is None:
                raise ValueError(f'{target} {code}: required opening/confirmation data missing')
            if policy == 'gap':
                if row['tradable'] and row['open']/row['preclose']-1 > one_atr:
                    rejected['opening_gap_gt_1ATR'] += 1
                    continue
            elif policy == 'confirm':
                later = next_day.get(target)
                if later is None or later > as_of:
                    rejected['confirmation_beyond_window'] += 1
                    continue
                if not row['tradable'] or not (row['close'] > row['open'] and row['close'] > row['preclose']):
                    rejected['confirmation_no_positive_close'] += 1
                    continue
                if any(target <= risk['execution_day'] <= later and (not risk.get('codes') or code in risk['codes']) for risk in risks):
                    rejected['confirmation_confirmed_risk'] += 1
                    continue
                rec = {**rec, 'original_target_session':target, 'target_session':later}
            else:
                raise ValueError(f'Unknown entry policy: {policy}')
        kept.append(rec)
    return kept, rejected


def exit_callback(original, policy):
    def signal(position, row, feature, day):
        original(position, row, feature, day)
        if position.get('exit_pending') or policy == 'base':
            return
        gain = row['close']/position['risk_basis']-1
        peak = max(position.get('research_peak_return', -math.inf), gain)
        position['research_peak_return'] = peak
        one_atr = position['factors']['atr_r']/2
        pending = None
        if 'fail' in policy and day == position['entry_date'] and row['close'] <= position['entry_price']:
            pending = ('first_close_failure', '买入首日完成收盘不高于实际买入价，下一可卖开盘全退')
        if pending is None and 'trail' in policy:
            trail = 2*one_atr if policy == 'trail2' else one_atr
            if peak >= trail and peak-gain >= trail:
                pending = ('atr_profit_trail', '完成收盘浮盈达到ATR启动标准后，从最高完成收盘回落ATR阈值，下一可卖开盘全退')
        if pending:
            position['exit_pending'] = dict(signal_date=day, reason=pending[0], detail=pending[1])
    return signal


def run_arm(engine, raw_features, original_exit, rows, recommendations, sessions, arm, sizing, risks, dividends, multipliers, dividend_tax, *, exact_publication=False, cache=None):
    end = sessions[-1]
    ma, factors = cache if cache is not None else raw_features(rows, recommendations, as_of=end)
    selected, rejected = select_entries(recommendations, rows, factors, arm['entry'], end, risks,
                                        exact_publication=exact_publication)
    # Features before and on each signal date are identical across arms. Reuse immutable MA values
    # and copy each selected signal's dictionary because fixed-weight mode changes its weight.
    engine.features = lambda _rows, recs, *, as_of: (ma, {r['id']:deepcopy(factors[r['id']]) for r in recs if r['id'] in factors})
    engine.close_signal = exit_callback(original_exit, arm['exit'])
    try:
        result = engine.simulate_v4(rows, selected, as_of=end, start=sessions[0],
                                    risk_events=risks, exact_publication=exact_publication,
                                    research_fixed_weight=.1 if sizing=='fixed10_robustness' else None,
                                    verified_dividends=dividends, dividend_tax=dividend_tax,
                                    verified_stock_multipliers=multipliers)
    finally:
        engine.features = raw_features
        engine.close_signal = original_exit
    return result, selected, dict(rejected)


def summarize(result, sessions):
    closed = result['closed_positions']
    returns = [p['total_net_return_pct'] for p in closed]
    win = [p for p in closed if p['total_net_pnl']>0]
    lose = [p for p in closed if p['total_net_pnl']<0]
    average = lambda values: statistics.mean(values) if values else None
    counts=Counter(p['sales'][-1]['reason'] for p in closed)
    return dict(status='complete', assets=result['total_assets'], return_pct=result['portfolio_return_pct'],
                drawdown_pct=result['metrics']['max_drawdown_pct'], closed=len(closed), wins=len(win),
                win_rate_pct=100*len(win)/len(closed) if closed else None, filled=len(closed)+len(result['open_positions']),
                open=len(result['open_positions']), marked_positive=result['metrics']['marked_positive'],
                mean_closed_pct=average(returns), mean_win_pct=average([p['total_net_return_pct'] for p in win]),
                mean_loss_pct=average([p['total_net_return_pct'] for p in lose]),
                profit_factor=sum(p['total_net_pnl'] for p in win)/-sum(p['total_net_pnl'] for p in lose) if lose else None,
                gross_win=sum(p['total_net_pnl'] for p in win),gross_loss=-sum(p['total_net_pnl'] for p in lose),
                exposure_pct=average([100*p['market_value']/p['equity'] for p in result['equity']]),
                fees=result['fees'],exit_reasons=dict(counts),skips=dict(Counter(x['reason'] for x in result['unfilled_recommendations'])),
                end_holding_pnl=sum(p['total_net_pnl'] for p in result['open_positions']))


def load_events(rows, facts):
    dates=sorted(rows);dividends={};multipliers={}
    for event in facts.get('dividends',[]):
        day,code=event['date'],event['code']
        if day not in rows or not dates.index(day):
            continue
        previous=dates[dates.index(day)-1]
        before=rows[previous].get(code);after=rows[day].get(code)
        size=event.get('stock_multiplier',1.)
        if before and after and abs((before['close']-event['price_adjustment'])/size-after['preclose'])<=.011:
            dividends[day,code]=event['cash_per_share']
            if size!=1.:multipliers[day,code]=size
    return dividends,multipliers


def aggregate(windows):
    output=[]
    for subset in ('expanded','strict130','formal'):
        for sizing in SPEC['sizing']:
            for arm in SPEC['arms']:
                for phase in ('development','evaluation','all'):
                    match=[v for v in windows if v['sample']==subset and v['sizing']==sizing and v['arm']==arm['id'] and (phase=='all' or v['phase']==phase)]
                    if not match:continue
                    ok=[v for v in match if v['status']=='complete']; n=len(ok);closed=sum(v['closed'] for v in ok);wins=sum(v['wins'] for v in ok)
                    output.append(dict(sample=subset,sizing=sizing,arm=arm['id'],phase=phase,windows=len(match),complete=n,positive=sum(v['return_pct']>0 for v in ok),
                                       mean_return_pct=statistics.mean(v['return_pct'] for v in ok) if n else None,
                                       mean_drawdown_pct=statistics.mean(v['drawdown_pct'] for v in ok) if n else None,
                                       worst_drawdown_pct=min((v['drawdown_pct'] for v in ok),default=None),
                                       closed=closed,wins=wins,win_rate_pct=100*wins/closed if closed else None,
                                       filled=sum(v['filled'] for v in ok),open=sum(v['open'] for v in ok),
                                       mean_exposure_pct=statistics.mean(v['exposure_pct'] for v in ok) if n else None,
                                       profit_factor=sum(v['gross_win'] for v in ok)/sum(v['gross_loss'] for v in ok) if any(v['gross_loss'] for v in ok) else None,
                                       chain_return_pct=100*(math.prod(1+v['return_pct']/100 for v in ok)-1) if n==len(match) else None))
    return output


def replay_sample(engine, rows, recommendations, folds, risks, dividends, multipliers, tax, sample, *, exact=False):
    raw_features, original_exit = engine.features, engine.close_signal
    windows=[]; positions=[]
    for fold,begin,end,phase in folds:
        sessions=[d for d in sorted(rows) if begin<=d<=end]
        if not sessions:continue
        window_rows={d:v for d,v in rows.items() if d<=sessions[-1]}
        eligible=[r for r in recommendations if (begin<=r['signal_date'] or sample=='formal') and sessions[0]<=r['target_session']<=sessions[-1]]
        relevant=[r for r in risks if sessions[0]<=r['execution_day']<=sessions[-1]]
        cache=raw_features(window_rows,eligible,as_of=sessions[-1])
        for sizing in SPEC['sizing']:
            for arm in SPEC['arms']:
                out=dict(sample=sample,fold=fold,phase=phase,start=sessions[0],end=sessions[-1],sizing=sizing,arm=arm['id'],signals=len(eligible))
                try:
                    result,selected,rejected=run_arm(engine,raw_features,original_exit,window_rows,eligible,sessions,arm,sizing,relevant,dividends,multipliers,tax,exact_publication=exact,cache=cache)
                    out.update(summarize(result,sessions),selected_signals=len(selected),entry_rejections=rejected)
                    for p in result['closed_positions']+result['open_positions']:
                        positions.append(dict(sample=sample,fold=fold,phase=phase,sizing=sizing,arm=arm['id'],position=p))
                except (ValueError,KeyError) as exc:
                    out.update(status='incomplete',detail=str(exc))
                windows.append(out)
                print(sample,fold,sizing,arm['id'],out['status'],out.get('return_pct'),out.get('wins'),out.get('closed'),out.get('detail',''),flush=True)
    return windows,positions


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-dir',type=Path,default=OUT.parent/'v4-forward-validation')
    parser.add_argument('--sample',choices=['all','expanded','strict130','formal'],default='all')
    parser.add_argument('--formal-project',type=Path,default=None)
    args=parser.parse_args();base=args.baseline_dir.resolve();sys.path.insert(0,str(base))
    from scan_rolling import Market, shift_month, dividend_tax
    engine=load_engine(base);market=Market();windows=[];positions=[]
    if args.sample in ('all','expanded','strict130'):
        samples=[('expanded',base),('strict130',base/'strict-130-reference')]
        if args.sample!='all':samples=[x for x in samples if x[0]==args.sample]
        all_recs=[json.loads((folder/'proxy-recommendations.json').read_text()) for _,folder in samples]
        codes={r['code'] for recs in all_recs for r in recs}
        facts=json.loads((base/'verified-events.json').read_text())
        additional=OUT/'additional-verified-events.json'
        if additional.exists():
            extra=json.loads(additional.read_text());facts['dividends']+=extra.get('dividends',[]);facts['risk_events']+=extra.get('risk_events',[])
            market.halts.update({r['date']:r for r in extra.get('halts',[])})
        rows={d:market.daily(d,codes) for d in market.dates if d<='2026-04-24'}
        dividends,multipliers=load_events(rows,facts)
        from datetime import date,timedelta
        folds=[(fold,fold,(date.fromisoformat(shift_month(fold,3))-timedelta(days=1)).isoformat(),'development' if fold in SPEC['development_folds'] else 'evaluation') for fold in SPEC['development_folds']+SPEC['evaluation_folds']]
        for (sample,_),recs in zip(samples,all_recs):
            result,fills=replay_sample(engine,rows,recs,folds,facts.get('risk_events',[]),dividends,multipliers,dividend_tax,sample)
            windows+=result;positions+=fills
    if args.sample=='formal' or (args.sample=='all' and args.formal_project):
        if not args.formal_project:raise ValueError('--formal-project required for actual archived recommendations')
        from a_share_phase_analyzer.leader_paper import load_inputs
        from a_share_phase_analyzer.leader_v4_inputs import repair_history,enrich
        project=args.formal_project.resolve();end='2026-12-21'
        rows,recs,sources,risks=load_inputs(project,end);sources=set(sources);repair_history(project,rows,recs,sources,end);enrich(project,recs,sources)
        # All historical recommendations with exact on-time publication are retained; model skips missing heat/quantity.
        result,fills=replay_sample(engine,rows,recs,[('formal_archive','2026-10-21',end,'supplementary')],risks,{}, {},dividend_tax,'formal',exact=True)
        windows+=result;positions+=fills
    stem='results' if args.sample=='all' else f'results-{args.sample}'
    write=lambda path,value:path.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    write(OUT/f'{stem}.json',dict(spec=SPEC,windows=windows,aggregate=aggregate(windows)))
    write(OUT/f'{stem}-positions-local.json',positions)


if __name__=='__main__':
    main()
