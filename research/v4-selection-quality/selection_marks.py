"""Independent signal-level fixed horizon marks, irrespective of account capacity."""
import argparse
from collections import Counter
import json
from pathlib import Path
import statistics
import sys

from run_quality import OUT, SPEC, apply_events, exclude_gap

HORIZONS=(1,3,5,10)


def summarize(items):
    result={}
    for h in HORIZONS:
        v=[a['marks'][str(h)] for a in items if str(h) in a['marks']]
        result[str(h)]=dict(n=len(v),wins=sum(x>0 for x in v),win_rate_pct=100*sum(x>0 for x in v)/len(v) if v else None,
                            mean_pct=statistics.mean(v) if v else None,median_pct=statistics.median(v) if v else None)
    return result


def compare(engine, rows, recs):
    indexes={d:i for i,d in enumerate(sorted(rows))};days=sorted(rows);records={};blocked=Counter()
    for rec in recs:
        d=rec['target_session'];code=rec['code'];row=rows[d].get(code)
        if row is None:
            blocked['missing_open']+=1;continue
        fill=engine._opening(row,code,engine.ReplayCosts(),sell=False)
        if fill is None:
            blocked['blocked_open']+=1;continue
        base=fill;previous=None;marks={}
        for offset in range(max(HORIZONS)):
            if indexes[d]+offset>=len(days):break
            bar=rows[days[indexes[d]+offset]].get(code)
            if bar is None:break
            if previous is not None and abs(bar['preclose']-previous)>.011:base*=bar['preclose']/previous
            previous=bar['close']
            if offset+1 in HORIZONS and bar['tradable'] and bar['volume']>0:marks[str(offset+1)]=(bar['close']/base-1)*100
        records[rec['id']]=dict(id=rec['id'],date=d,marks=marks)
    return records,dict(blocked)


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--baseline-dir',type=Path,required=True);parser.add_argument('--prior-research-dir',type=Path,required=True)
    args=parser.parse_args();base=args.baseline_dir.resolve();sys.path.insert(0,str(base));import scan_rolling as original;import partial_engine as engine
    scans={s:json.loads((OUT/f'{s}-scan-local.json').read_text()) for s in ('expanded','strict130')};codes={r['code'] for x in scans.values() for rs in x['recommendations'].values() for r in rs}
    market=original.Market();rows={d:market.daily(d,codes) for d in market.dates if d<='2026-04-24'}
    facts=json.loads((base/'verified-events.json').read_text())
    for path in [args.prior_research_dir/'additional-verified-events.json',OUT/'additional-verified-events.json']:
        if path.exists():
            extra=json.loads(path.read_text());facts['halts']+=extra.get('halts',[]);facts['dividends']+=extra.get('dividends',[])
    apply_events(market,rows,facts)
    output=[]
    for sample,scan in scans.items():
        modes=scan['recommendations'];recs={r['id']:r for rs in modes.values() for r in rs if '2024-07-01'<=r['target_session']<='2026-03-31'}
        path,blocked=compare(engine,rows,list(recs.values()))
        baseline={r['id'] for r in modes['baseline'] if r['id'] in recs}
        for name,rs in modes.items():
            ids={r['id'] for r in rs if r['id'] in recs}
            for phase,begin,end in [('all','2024-07-01','2026-03-31'),('evaluation','2025-04-01','2026-03-31')]:
                selected=[path[k] for k in sorted(ids&path.keys()) if begin<=path[k]['date']<=end]
                new=[path[k] for k in sorted(ids-baseline) if k in path and begin<=path[k]['date']<=end]
                removed=[path[k] for k in sorted(baseline-ids) if k in path and begin<=path[k]['date']<=end]
                output.append(dict(sample=sample,selector=name,phase=phase,selected=summarize(selected),added_vs_original=summarize(new),removed_vs_original=summarize(removed)))
    (OUT/'signal-marks-summary.json').write_text(json.dumps(output,ensure_ascii=False,indent=2,allow_nan=False)+'\n')


if __name__=='__main__':main()
