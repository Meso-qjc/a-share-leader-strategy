"""Rescan the original article gate and collect strictly dated quality factors."""
from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import defaultdict, deque, Counter
import datetime as dt
import json
from pathlib import Path
import sys

import pandas as pd

OUT=Path(__file__).resolve().parent


def volume_quality(bars):
    """Previous five sessions' volume direction, then today's close location."""
    if len(bars)<7:
        return None, None, None
    prior=bars[-7:-1]
    up=sum(b.volume for a,b in zip(prior,prior[1:]) if b.close>a.close)
    down=sum(b.volume for a,b in zip(prior,prior[1:]) if b.close<a.close)
    today=bars[-1]
    location=(today.close-today.low)/(today.high-today.low) if today.high>today.low else None
    if up+down<=0 or location is None:
        return None, None, location
    share=up/(up+down)
    return share>.5 and location>=.75, share, location


def previous_support(audit):
    if not audit or not audit.get('complete') or not audit.get('valid'):
        return None
    return 2*audit['up']>=audit['valid'] and 10*audit['negative']<audit['valid'] and len(audit['strong'])>=3


def any_known(flags):
    if any(v is True for v in flags):return True
    return None if any(v is None for v in flags) else False


def quality_flags(pick, previous, volume, limit):
    theme=any_known([previous_support(a) for a in previous])
    if not pick['is_group_front']:
        leader=False
    else:
        code=pick['code'];group=str(int(limit(code)))
        front=[]
        for audit in previous:
            support=previous_support(audit)
            if support is False:front.append(False)
            elif support is True and audit.get('passes') is True:
                front.append(audit.get('fronts',{}).get(group)==code)
            else:front.append(None)
        leader=any_known(front)
    return {'theme':theme,'volume':volume,'leader':leader}


def rank_key(pick, limit):
    return (-pick['article_entry']['priority'],-limit(pick['code']),-pick['history']['streak'],-pick['trend']['return20_pct'],pick['code'])


def choose_quality(picks, mode, limit):
    if mode=='baseline':
        accepted=picks
        key=lambda p:rank_key(p,limit)
    elif mode=='quality':
        accepted=[p for p in picks if sum(v is True for v in p['quality'].values())>=2]
        key=lambda p:(*rank_key(p,limit)[:2],-sum(v is True for v in p['quality'].values()),*rank_key(p,limit)[2:])
    else:
        accepted=[p for p in picks if p['quality'][mode] is True]
        key=lambda p:rank_key(p,limit)
    unique={}
    for p in sorted(accepted,key=key):unique.setdefault(p['code'],p)
    return list(unique.values())[:2]


def prepare_members(intervals, days):
    """Sweep inclusive intervals across dated sessions, preserving concept-code order."""
    groups={};events=defaultdict(list)
    for code,frame in intervals.groupby('concept_code'):
        groups[code]=frame.concept_name.iloc[0]
        for entry in frame.itertuples(index=False):
            start=bisect_left(days,entry.in_date);end=bisect_right(days,entry.out_date)
            if start<end:
                events[start].append((code,entry.stock,True))
                events[end].append((code,entry.stock,False))
    return groups,events


def scan(base, source, market, module, selection, *, sample):
    # Existing frozen gate; caches only values for the same completed day.
    originals={name:getattr(selection,name) for name in ('_move','limit_history','_trend','detect_leader_patterns')}
    caches={name:{} for name in originals}
    def cached(name,key,*args,**kw):
        if key not in caches[name]:caches[name][key]=originals[name](*args,**kw)
        return caches[name][key]
    selection._move=lambda row:cached('_move',id(row),row)
    selection.limit_history=lambda b,c:cached('limit_history',(id(b),c),b,c)
    selection._trend=lambda b:cached('_trend',id(b),b)
    # All calls occur only for majority-up pools. The pattern implementation only
    # distinguishes sector_up_ratio <.50; caching by its weak/strong Boolean is exact.
    selection.detect_leader_patterns=lambda b,c,**kw:cached('detect_leader_patterns',(id(b),c,kw.get('sector_up_ratio') is not None and kw['sector_up_ratio']<.5),b,c,**kw)
    try:
        original_spec=json.loads((source/'rolling_spec.json').read_text())
        intervals=pd.read_csv(source/'concept-intervals-clean.csv',dtype=str)
        intervals=intervals[~intervals.concept_name.isin(original_spec['exclude_concepts'])].copy()
        intervals['stock']=intervals.stock_code.str[:6]
        intervals=intervals[intervals.stock_code.str.endswith(('.XSHG','.XSHE'))]
        days=[d for d in market.dates if original_spec['warmup_start']<=d<=original_spec['concept_cutoff']]
        groups,events=prepare_members(intervals,days);members=defaultdict(set)
        previous={code:deque(maxlen=2) for code in groups}
        histories={};prior=set();recs={k:[] for k in ['baseline','theme','volume','leader','quality']};recorded=[];audit=[];next_days=dict(zip(days,days[1:]))
        for n,day in enumerate(days):
            # Removals precede additions if one member's adjacent intervals meet at a market-session boundary.
            for code,stock,add in sorted(events[n],key=lambda a:a[2]):
                if add:members[code].add(stock)
                else:members[code].discard(stock)
            for c in caches.values():c.clear()
            daily=market.daily(day)
            selection.append_completed(histories,dt.date.fromisoformat(day),daily)
            for bars in histories.values():
                if len(bars)>65:del bars[:-65]
            if day<original_spec['signal_start']:
                continue
            picks=[];pools={};scope=Counter()
            for code,name in groups.items():
                active=sorted(c for c in members[code] if market.listed(day,c) is not False)
                support=None
                if active:
                    pool=dict(name=name,members=active,count=len(active),complete=True,verified_codes=active)
                    support,candidates=selection.screen(pool,daily,histories,prior,set())
                    scope['pools']+=1;scope['complete']+=bool(support.get('complete'));scope['passes']+=bool(support.get('passes'))
                    pools[code]=support
                    prior_two=list(previous[code]);prior_two=[None]*(2-len(prior_two))+prior_two
                    for pick in candidates:
                        price_factor,share,location=volume_quality(histories[pick['code']])
                        flags=quality_flags(pick,prior_two,price_factor,selection._limit)
                        rank=rank_key(pick,selection._limit)
                        # Keep all original gate qualifiers, including overlapping concept membership.
                        enriched={**pick,'quality':flags,'up_volume_share':share,'close_location':location,'concept_code':code,
                                  'prior_support': [previous_support(item) for item in prior_two],
                                  'prior_fronts':[item.get('fronts',{}) if item else None for item in prior_two]}
                        picks.append(enriched)
                previous[code].append(support)
            base_picks=selection.choose(picks)
            ours=choose_quality(picks,'baseline',selection._limit)
            assert [(a['code'],a['pool']) for a in base_picks]==[(a['code'],a['pool']) for a in ours]
            if day in next_days:
                for mode in recs:
                    for rank,p in enumerate(choose_quality(picks,mode,selection._limit) if mode!='baseline' else base_picks,1):
                        support=pools[p['concept_code']];c=p['code']
                        recs[mode].append(dict(id=f'{day}-{c}',code=c,name=c,signal_date=day,target_session=next_days[day],rank=rank,
                            source_report=p['pool'],publication_too_late=False,explicit_publication=None,
                            heat=module.heat_profile(support['up']/support['valid'],support['valid'],len(support['strong'])-int(c in support['strong'])),
                            route=p['article_entry']['routes'][0]['id'],pool=p['pool'],quality=p['quality'],up_volume_share=p['up_volume_share'],close_location=p['close_location'],
                            prior_support=p['prior_support'],prior_fronts=p['prior_fronts']))
                prior.update(p['code'] for p in base_picks)  # dated baseline identity, common to all arms
            recorded.extend(dict(date=day,code=p['code'],pool=p['pool'],quality=p['quality'],up_volume_share=p['up_volume_share'],close_location=p['close_location'],route=p['article_entry']['routes'][0]['id']) for p in picks)
            audit.append(dict(date=day,scope=dict(scope),qualified=len({p['code'] for p in picks}),selected={k:sum(r['signal_date']==day for r in v[-2:]) for k,v in recs.items()}))
            if n%25==0:print(sample,day,{k:len(v) for k,v in recs.items()},flush=True)
        expected=json.loads((source/'proxy-recommendations.json').read_text());observed=recs['baseline']
        fields=('id','code','signal_date','target_session','rank','pool','route','heat')
        expected_list=[tuple(x[k] for k in fields) for x in expected];observed_list=[tuple(x[k] for k in fields) for x in observed]
        equal=expected_list==observed_list
        if not equal:
            print('baseline mismatch',sample,len(expected),len(observed),'only expected',list(set(expected_list)-set(observed_list))[:8],'only observed',list(set(observed_list)-set(expected_list))[:8],flush=True)
        result={'sample':sample,'baseline_matches_archived':equal,'expected_signals':len(expected),'observed_signals':len(observed),'candidates':recorded,'recommendations':recs,'audit':audit}
        (OUT/f'{sample}-scan-local.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+'\n')
        if not equal:raise ValueError(f'{sample}: original ranking not reconciled')
    finally:
        for name,fn in originals.items():setattr(selection,name,fn)
    print(sample,'complete',len(audit),{k:len(v) for k,v in recs.items()},flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline-dir',type=Path,default=OUT.parent/'v4-forward-validation')
    parser.add_argument('--sample',choices=['expanded','strict130','all'],default='all')
    args=parser.parse_args();base=args.baseline_dir.resolve();sys.path.insert(0,str(base))
    import scan_rolling as original
    import a_share_leader.selection as selection
    for name,folder in [('expanded',base),('strict130',base/'strict-130-reference')]:
        if args.sample not in (name,'all'):continue
        market=original.Market()
        if name=='strict130':market.halts={}
        scan(base,folder,market,original,selection,sample=name)
