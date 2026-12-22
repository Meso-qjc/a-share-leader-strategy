"""Rebuild original 130-concept coverage sensitivity from the three public releases.

Only locally downloaded source CSVs and prepared market inputs are used.
"""
import argparse
import json
from pathlib import Path
import sys
import pandas as pd

OUT=Path(__file__).resolve().parent
FILES=('concepts-2026-04-24.csv','concepts-2026-05-08.csv','all_concepts_pit_scd.csv')


def clean(source):
    unique=pd.read_csv(source,dtype=str).drop_duplicates()
    invalid=unique[(unique.in_date>unique.out_date)|unique.concept_name.isna()]
    bad=set(invalid.concept_code)
    ambiguous=unique.groupby('concept_code').concept_name.nunique()
    bad.update(ambiguous[ambiguous!=1].index)
    good=unique[~unique.concept_code.isin(bad)].copy()
    ordered=good.sort_values(['concept_code','stock_code','in_date','out_date'])
    previous=ordered.groupby(['concept_code','stock_code']).out_date.shift()
    overlap=ordered[previous.notna() & (ordered.in_date<=previous)]
    bad.update(overlap.concept_code)
    return good[~good.concept_code.isin(bad)]


def build(base, output, *, scan):
    frames=[clean(base/name) for name in FILES]
    common=set.intersection(*(set(frame.concept_code) for frame in frames))
    selected=frames[0][frames[0].concept_code.isin(common)]
    assert len(common)==130 and len(selected)==14821,(len(common),len(selected))
    output.mkdir(exist_ok=True,parents=True)
    if (output/'concept-intervals-clean.csv').exists():raise ValueError('Preserve existing strict reference; use another output directory')
    selected.to_csv(output/'concept-intervals-clean.csv',index=False)
    if scan:
        sys.path.insert(0,str(base))
        import scan_rolling as original
        market=original.Market()
        # The original strict membership scan preceded subsequent verified halt repairs.
        market.halts={}
        original.OUT=output
        original.SPEC=json.loads((OUT/'strict-reference-spec.json').read_text())
        recommendations,breadth=original.scan(market)
        original.FACTS=json.loads((OUT/'strict-reference-events.json').read_text())
        market.halts={item['date']:item for item in original.FACTS.get('halts',[])}
        original.run_windows(market,recommendations,breadth)
    print('Strict concept reference',output,len(common),len(selected))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-dir',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--scan',action='store_true')
    args=parser.parse_args();build(args.baseline_dir.resolve(),args.output.resolve(),scan=args.scan)
