"""Measure all normally openable original signals at fixed session horizons.

Each hypothetical opening is evaluated separately, irrespective of portfolio capacity or
later strategy exits. Returns are gross completed-close marks, price-bridge adjusted,
not executable sell results. No optimization or rule selection is performed here.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import statistics
import sys

from run_experiments import load_engine
from diagnose import load

OUT=Path(__file__).resolve().parent
HORIZONS=(1,3,5,10)


def compare(base):
    market,recs,rows=load(base)
    supplement=OUT/'additional-verified-events.json'
    if supplement.exists():
        for halt in json.loads(supplement.read_text()).get('halts',[]):
            day,code=halt['date'],halt['code']
            market.halts[day]=halt
            if day in rows and code not in rows[day]:
                rows[day].update(market.daily(day,{code}))
    engine=load_engine(base);_,factors=engine.features(rows,recs,as_of=max(rows))
    days=sorted(rows);indexes={d:i for i,d in enumerate(days)}
    records=[];missing=Counter()
    for rec in recs:
        target=rec['target_session'];factor=factors.get(rec['id'])
        if not '2024-07-01' <= target <= '2026-03-31':continue
        if factor is None:
            missing['signal_factors_missing']+=1;continue
        code=rec['code'];row=rows[target].get(code)
        if row is None:
            missing['target_quote_missing']+=1;continue
        if not row['tradable'] or row['st']:
            missing['not_tradable_open']+=1;continue
        fill=engine._opening(row,code,engine.ReplayCosts(),sell=False)
        if fill is None:
            missing['blocked_open']+=1;continue
        base_price=fill;previous=None;values={};start=indexes[target]
        for offset in range(max(HORIZONS)):
            if start+offset>=len(days):break
            day=days[start+offset];bar=rows[day].get(code)
            if bar is None:
                missing['path_quote_gap']+=1;break
            if previous is not None and abs(bar['preclose']-previous)>.011:
                base_price*=bar['preclose']/previous
            previous=bar['close']
            if offset+1 in HORIZONS and bar['tradable'] and bar['volume']>0:
                values[str(offset+1)]=(bar['close']/base_price-1)*100
        one_atr=factor['atr_r']/2
        records.append({'id':rec['id'],'date':target,'route':rec['route'],'gap_atr':(row['open']/row['preclose']-1)/one_atr,
                        'extension_atr':factor['distance_to_ma17']/one_atr,'returns':values})
    def aggregate(items):
        out={}
        for h in HORIZONS:
            v=[r['returns'][str(h)] for r in items if str(h) in r['returns']]
            out[str(h)]={'count':len(v),'positive':sum(x>0 for x in v),'positive_pct':100*sum(x>0 for x in v)/len(v) if v else None,
                         'mean_pct':statistics.mean(v) if v else None,'median_pct':statistics.median(v) if v else None}
        return out
    out={'all':aggregate(records),'gap_le_1ATR':aggregate([r for r in records if r['gap_atr']<=1]),
         'gap_gt_1ATR':aggregate([r for r in records if r['gap_atr']>1]),
         'extension_le_3ATR':aggregate([r for r in records if r['extension_atr']<=3]),
         'extension_gt_3ATR':aggregate([r for r in records if r['extension_atr']>3])}
    return {'normally_openable_signals':len(records),'missing_or_blocked':dict(missing),'horizons':out},records


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-dir',type=Path,default=OUT.parent/'v4-forward-validation')
    args=parser.parse_args();result,records=compare(args.baseline_dir.resolve())
    (OUT/'signal-followthrough-summary.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    (OUT/'signal-followthrough-local.json').write_text(json.dumps(records,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(result,ensure_ascii=False,indent=2))
