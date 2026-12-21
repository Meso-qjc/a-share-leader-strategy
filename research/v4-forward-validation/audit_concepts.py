"""Audit three public release vintages and retain only internally consistent concepts."""
from pathlib import Path
import hashlib
import json
import pandas as pd

OUT = Path(__file__).resolve().parent
FILES = {'2026-04-24': 'concepts-2026-04-24.csv', '2026-05-08': 'concepts-2026-05-08.csv',
         '2026-05-15': 'all_concepts_pit_scd.csv'}


def main():
    clean = {}; audits = {}; raw_data = {}
    for date, filename in FILES.items():
        path = OUT / filename
        raw = pd.read_csv(path, dtype=str)
        unique = raw.drop_duplicates().copy()
        # Names are presentation metadata. Recover unnamed members only when the
        # same concept identifier has exactly one non-null name within this release.
        names = unique.dropna(subset=['concept_name'])
        name_counts = names.groupby('concept_code').concept_name.nunique()
        name_map = names.drop_duplicates('concept_code').set_index('concept_code').concept_name
        recovered = unique.concept_name.isna() & unique.concept_code.isin(name_counts[name_counts == 1].index)
        unique.loc[recovered,'concept_name'] = unique.loc[recovered,'concept_code'].map(name_map)
        unique=unique.drop_duplicates()
        invalid = unique[(unique.in_date > unique.out_date) | unique.concept_name.isna()]
        bad_groups = set(invalid.concept_code)
        # Exclude every group with a malformed interval or ambiguous identifier;
        # dropping only the bad member would inflate its apparent breadth.
        ambiguous = unique.groupby('concept_code').concept_name.nunique()
        bad_groups.update(ambiguous[ambiguous != 1].index)
        good = unique[~unique.concept_code.isin(bad_groups)].copy()
        assert not (good.in_date > good.out_date).any()
        # Check overlapping membership intervals for the same code and stock.
        order = good.sort_values(['concept_code','stock_code','in_date','out_date'])
        last_end = order.groupby(['concept_code','stock_code']).out_date.shift()
        overlap = order[last_end.notna() & (order.in_date <= last_end)]
        bad_groups.update(overlap.concept_code)
        good = good[~good.concept_code.isin(bad_groups)]
        clean[date] = good
        raw_data[date] = unique
        audits[date] = dict(file=filename, sha256=hashlib.sha256(path.read_bytes()).hexdigest(), raw_rows=len(raw),
            duplicate_rows=int(raw.duplicated().sum()), reversed_rows=int((raw.in_date>raw.out_date).sum()),
            missing_name_rows=int(raw.concept_name.isna().sum()), recovered_unique_names=int(recovered.sum()), invalid_unique=len(invalid), overlap_rows=len(overlap),
            total_concepts=int(unique.concept_code.nunique()), excluded_concepts=len(bad_groups),
            clean_concepts=int(good.concept_code.nunique()), clean_intervals=len(good))
    common = set.intersection(*(set(f.concept_code) for f in clean.values()))
    earliest = min(FILES)
    baseline = clean[earliest][clean[earliest].concept_code.isin(common)].copy()
    comparisons = []
    for day in ('2023-12-18','2024-06-03','2024-12-18','2025-06-03','2025-12-18','2026-04-24'):
        memberships = [set(zip(a.concept_code,a.stock_code)) for f in clean.values()
                       for a in [f[f.concept_code.isin(common) & (f.in_date<=day) & (f.out_date>=day)]]]
        comparisons.append(dict(date=day,counts=[len(v) for v in memberships],
            first_last_symmetric_difference=len(memberships[0]^memberships[-1])))
    baseline.to_csv(OUT/'concept-intervals-clean.csv',index=False)
    report=dict(source='https://github.com/tycallen/jquant_data_sync/releases',first_release=earliest,
         versions=audits,common_clean_concepts=len(common),clean_intervals=len(baseline),
         comparison=comparisons,eligible_through=earliest,
         classification='third-party historical concept proxy; retrospective initial history and source completeness unverified; no risk/business confirmation',
         latest_release_after_cutoff='not carried forward beyond observed archive date')
    (OUT/'concept-audit.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(report,ensure_ascii=False,indent=2))

if __name__ == '__main__':main()
