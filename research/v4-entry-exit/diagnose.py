"""Audit prior fourth-version fills in a development interval without tuning on later folds."""
import argparse
import json
from collections import defaultdict
from pathlib import Path
import statistics
import sys

OUT = Path(__file__).resolve().parent
BASE = OUT.parent/'v4-forward-validation'


def grouped(trades, key):
    groups=defaultdict(list)
    for item in trades:
        groups[key(item)].append(item)
    return {str(k): summarize(v) for k,v in sorted(groups.items(),key=lambda kv:str(kv[0]))}


def summarize(trades):
    if not trades:
        return {'n':0}
    ret=[t['net_return_pct'] for t in trades];wins=[t for t in trades if t['pnl']>0]
    losers=[t for t in trades if t['pnl']<=0]
    vals=lambda key:[t[key] for t in trades if t.get(key) is not None]
    avg=lambda x:statistics.mean(x) if x else None
    return dict(n=len(trades),wins=len(wins),win_rate_pct=100*len(wins)/len(trades),mean_return_pct=avg(ret),median_return_pct=statistics.median(ret),
                net_pnl=round(sum(t['pnl'] for t in trades),2),mean_win_pct=avg([t['net_return_pct'] for t in wins]),mean_loss_pct=avg([t['net_return_pct'] for t in losers]),
                mean_held_sessions=avg(vals('held_sessions')),first_close_positive=sum((t.get('first_return_pct') or 0)>0 for t in trades),
                peak_ge_one_atr=sum(t['peak_atr']>=1 for t in trades),peak_ge_one_limit=sum(t['peak_return_pct']>=100*t['limit'] for t in trades),
                losers_that_reached_one_atr=sum(t['peak_atr']>=1 for t in losers),losers_that_reached_one_limit=sum(t['peak_return_pct']>=100*t['limit'] for t in losers),
                losers_positive_first_close=sum((t.get('first_return_pct') or 0)>0 for t in losers),
                mean_peak_return_pct=avg(vals('peak_return_pct')),mean_giveback_pp=avg(vals('giveback_pp')))


def load(base):
    sys.path.insert(0, str(base))
    from scan_rolling import Market
    market=Market(); recs=json.loads((base/'proxy-recommendations.json').read_text());codes={r['code'] for r in recs};days=[d for d in market.dates if d<='2026-04-24'];rows={d:market.daily(d,codes) for d in days};return market,recs,rows


def analyze(base,rows,recs,*,folds):
    try:
        from v4_research import features, rate
    except ImportError:
        from a_share_phase_analyzer.leader_v4 import features, rate
    chosen={r['id']:r for r in recs};events=json.loads((base/'rolling-trades.json').read_text());_,factors=features(rows,recs,as_of=max(rows));group=defaultdict(list)
    for e in events:
        if e['model']=='v4' and e['fold'] in folds:group[e['fold'],e['position_id']].append(e)
    days=sorted(rows);out=[]
    for (fold,key),es in group.items():
        buy=next((e for e in es if e['action']=='buy'),None);sale=next((e for e in es if e['action']=='sell'),None)
        if not buy or not sale:continue
        r=chosen[key];f=factors[key];code=buy['code'];entry=buy['date'];exit_=sale['date'];basis=buy['price'];signal=rows[r['signal_date']][code];opening=rows[entry][code];atr=f['atr14'];previous=None;ratio=1.;closes=[]
        # Completed closes before exit open, with point-in-time price bridge applied to returns.
        for day in days[days.index(entry):days.index(exit_)]:
            b=rows[day].get(code)
            if not b or not b['tradable']:continue
            if previous is not None and abs(b['preclose']-previous)>.011:ratio*=b['preclose']/previous
            closes.append((b['close']/(basis*ratio)-1)*100);previous=b['close']
        if not closes:raise ValueError(key+' no held closes')
        pnl=sale['net_proceeds']+sum(e.get('credit',0) for e in es if e['action']=='dividend')-buy['gross_outlay'];net=pnl/buy['gross_outlay']*100;peak=max(closes);peak_atr=peak/100/(atr/signal['close']);limit=rate(code)
        out.append(dict(fold=fold,id=key,code=code,route=r['route'],pool=r['pool'],reason=sale['reason'],pnl=pnl,net_return_pct=net,held_sessions=len(closes),
                        extension_atr=(signal['close']-f['ma17'])/atr,opening_gap_atr=(opening['open']-opening['preclose'])/atr,
                        opening_gap_pct=(opening['open']/opening['preclose']-1)*100,first_return_pct=closes[0],third_return_pct=closes[2] if len(closes)>=3 else None,
                        peak_return_pct=peak,peak_atr=peak_atr,limit=limit,giveback_pp=peak-net,initial_risk_pct=f['atr_r']*100,heat=f['heat']))
    return out


def audit(trades):
    return dict(overall=summarize(trades),reason=grouped(trades,lambda t:t['reason']),route=grouped(trades,lambda t:t['route']),
                extension_atr=grouped(trades,lambda t:'<=2' if t['extension_atr']<=2 else '2–3' if t['extension_atr']<=3 else '>3'),
                opening_gap_atr=grouped(trades,lambda t:'<=0' if t['opening_gap_atr']<=0 else '0–0.5' if t['opening_gap_atr']<=.5 else '0.5–1' if t['opening_gap_atr']<=1 else '>1'),
                first_close=grouped(trades,lambda t:'positive' if t['first_return_pct']>0 else 'nonpositive'),
                peak=grouped(trades,lambda t:'never+1ATR' if t['peak_atr']<1 else '1ATR to 1limit' if t['peak_return_pct']<100*t['limit'] else '>=1limit'))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-dir',type=Path,default=BASE)
    parser.add_argument('--all',action='store_true',help='Run after research recipes are frozen')
    args=parser.parse_args();base=args.baseline_dir.resolve()
    _,recs,rows=load(base)
    dev=['2024-07-01','2024-10-01','2025-01-01']
    test=['2025-04-01','2025-07-01','2025-10-01','2026-01-01']
    trades=analyze(base,rows,recs,folds=dev+test if args.all else dev)
    if args.all:
        result={'full':audit(trades),'development':audit([t for t in trades if t['fold'] in dev]),
                'evaluation':audit([t for t in trades if t['fold'] in test])}
        path=OUT/'diagnostics-all.json'
        (OUT/'diagnostics-positions-local.json').write_text(json.dumps(trades,indent=2,ensure_ascii=False)+'\n')
    else:
        result={'folds':dev,'diagnostics':audit(trades)}
        path=OUT/'development-diagnostics.json'
    path.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    print(json.dumps(result,indent=2,ensure_ascii=False))
