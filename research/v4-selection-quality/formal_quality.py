"""Supplementary validation on actual published recommendation archive only."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

from scan_quality import quality_flags
from run_quality import OUT, replay, aggregate


def normalized_pool(record):
    if not record or record.get('membership_complete') is not True or record.get('missing_quotes') or record.get('absent_dated_close_codes'):
        return None
    support=record.get('support')
    if support:
        valid=support.get('member_valid');up=round(valid*support['up_ratio']) if valid and support.get('up_ratio') is not None else None
        strong=support.get('strong_codes');negative=support.get('negative_peer_count')
        historical=record.get('history_complete');attempted=record.get('history_attempted');fronts=record.get('fronts') or {}
    else:
        valid=record.get('valid',record.get('valid_members'));up=record.get('up',record.get('up_count'))
        strong=record.get('strong_codes',record.get('strong_members'));negative=record.get('serious_negative',record.get('negative',record.get('negative_count')))
        historical=record.get('history_complete',record.get('daily_complete'));attempted=record.get('history_attempted',record.get('daily_attempted'));fronts=record.get('fronts') or {}
    if not valid or up is None or not isinstance(strong,list) or negative is None:return None
    if any(not isinstance(v,(int,float)) for v in (up,negative)):return None
    passes=2*up>=valid and 10*negative<valid and len(strong)>=3 and historical==attempted==valid and bool(fronts)
    return dict(complete=True,valid=valid,up=up,strong=strong,negative=negative,passes=passes,fronts=fronts)


def volume_factor(rows, dates, index, code):
    current=rows[dates[index]].get(code)
    if not current or not current['tradable'] or current['high']<=current['low']:return None
    active=[]
    for d in reversed(dates[:index]):
        row=rows[d].get(code)
        if row is None:return None
        if row['tradable']:
            active.append(row)
            if len(active)==5:break
    if len(active)<5:return None
    up=sum(r['volume'] for r in active if r['close']>r['preclose']);down=sum(r['volume'] for r in active if r['close']<r['preclose'])
    if up+down<=0:return None
    location=(current['close']-current['low'])/(current['high']-current['low'])
    return up>down and location>=.75


def add_flags(project,rows,recs,engine):
    dates=sorted(rows);indexes={d:i for i,d in enumerate(dates)};needed=defaultdict(set);info={}
    for rec in recs:
        day=rec['signal_date'];code=rec['code'];document=json.loads(Path(rec['source_report']).read_text())
        candidate=next(c for c in document['conditional_candidates'] if c.get('quote',c)['code']==code)
        pool=candidate.get('industry');i=indexes.get(day)
        if pool and i is not None:
            prior=dates[max(0,i-2):i]
            for d in [day,*prior]:needed[d].add(pool)
            info[rec['id']]=(pool,prior,candidate.get('is_group_front'))
    evidence={};research=project/'output/leader/research'
    for day,pools in needed.items():
        # Prefer compact contemporaneous audit first. Use complete dated scan only where the compact audit lacks fields.
        for path in [research/f'{day}-pool-audit.json',research/f'{day}-strict-concepts-verified-close.json']:
            if not path.exists() or all((day,p) in evidence and evidence[day,p].get('fronts') for p in pools):continue
            doc=json.loads(path.read_text())
            if doc.get('trade_date',doc.get('date'))!=day:continue
            for p in doc.get('pools',doc.get('sectors',[])) or []:
                if p.get('name') not in pools:continue
                value=normalized_pool(p)
                if value and ((day,p['name']) not in evidence or value.get('fronts')):evidence[day,p['name']]=value
    for rec in recs:
        day=rec['signal_date'];code=rec['code'];i=indexes.get(day);pool,prior,front=info.get(rec['id'],(None,[],None))
        prior_pools=[evidence.get((d,pool)) for d in prior];prior_pools=[None]*(2-len(prior_pools))+prior_pools
        if front is None and pool and evidence.get((day,pool),{}).get('fronts'):
            front=evidence[day,pool]['fronts'].get(str(int(engine.rate(code)*100)))==code
        volume=volume_factor(rows,dates,i,code) if i is not None else None
        flags=quality_flags({'code':code,'is_group_front':front},prior_pools,volume,lambda c:engine.rate(c)*100)
        if front is None:flags['leader']=None
        rec['quality']=flags
    return recs


def filtered_sets(recs):
    result={'baseline':recs}
    for key in ['theme','volume','leader']:
        result[key]=[r for r in recs if r['quality'][key] is True]
    result['quality']=[r for r in recs if sum(v is True for v in r['quality'].values())>=2]
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-dir',type=Path,required=True);parser.add_argument('--project',type=Path,required=True)
    args=parser.parse_args();base=args.baseline_dir.resolve();project=args.project.resolve();sys.path.insert(0,str(base))
    import scan_rolling as original
    import partial_engine as engine
    from a_share_phase_analyzer.leader_paper import load_inputs
    from a_share_phase_analyzer.leader_v4_inputs import repair_history,enrich
    end='2026-12-21';rows,recs,sources,risks=load_inputs(project,end);sources=set(sources);repair_history(project,rows,recs,sources,end);enrich(project,recs,sources)
    recs=[r for r in recs if r['target_session']<=end]
    recs=add_flags(project,rows,recs,engine);complete=[r for r in recs if all(v is not None for v in r['quality'].values())]
    coverage={'archive_total':len(recs),'on_time_explicit':sum(bool(r.get('explicit_publication')) and not r.get('publication_too_late') for r in recs),
              'complete_factor_count':len(complete),'complete_on_time':sum(bool(r.get('explicit_publication')) and not r.get('publication_too_late') for r in complete),
              'factors':{k:dict(Counter(str(r['quality'][k]) for r in recs)) for k in ('theme','volume','leader')}}
    print('Formal coverage',coverage,flush=True)
    folds=[('formal_archive','2026-10-21',end,'supplementary')];windows=[];positions=[]
    for label,rs in [('formal',recs),('formal_complete',complete)]:
        result,fills=replay(engine,rows,filtered_sets(rs),folds,label,risks,{}, {},original.dividend_tax,exact=True)
        windows+=result;positions+=fills
    (OUT/'formal-results.json').write_text(json.dumps(dict(coverage=coverage,windows=windows,aggregate=aggregate(windows)),ensure_ascii=False,indent=2,allow_nan=False)+'\n')
    (OUT/'formal-positions-local.json').write_text(json.dumps(positions,ensure_ascii=False,indent=2,allow_nan=False)+'\n')


if __name__=='__main__':main()
