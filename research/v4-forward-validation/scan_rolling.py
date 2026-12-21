"""Run the frozen public selector on dated concept intervals and independently audited bars."""
from __future__ import annotations
import calendar
import datetime as dt
import gzip
import json
import math
from pathlib import Path
import sys
from collections import defaultdict
import numpy as np
import pandas as pd

from v4_research import simulate_v4, heat_profile
from legacy_research import simulate as simulate_v3
from a_share_leader.tail_exit import Breadth
from a_share_leader.execution import IncompleteReplayInput, is_sh_sz_a_share
from validation_metrics import metrics, empty_account

OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[1]
SPEC=json.loads((OUT/'rolling_spec.json').read_text())
FACTS=json.loads((OUT/'verified-events.json').read_text()) if (OUT/'verified-events.json').exists() else {}
PUBLIC=ROOT/'src'
sys.path.insert(0,str(PUBLIC))
from a_share_leader.selection import append_completed, choose, screen


class Market:
    def __init__(self):
        with np.load(OUT/'market-arrays.npz') as payload:
            self.arrays={k:payload[k] for k in payload.files}
        self.dates=self.arrays['dates'].tolist()
        self.symbols=self.arrays['symbols'].tolist()
        self.codes=[s[:6] for s in self.symbols]
        assert len(set(self.codes))==len(self.codes)
        self.index={code:i for i,code in enumerate(self.codes)}
        self.day_index={d:i for i,d in enumerate(self.dates)}
        self.manifest=json.loads((OUT/'daily-manifest.json').read_text())['nodes']
        self.dates=sorted(set(self.dates)|set(self.manifest))
        self.halts={r['date']:r for r in FACTS.get('halts',[])}

    def row(self,j,i):
        a=self.arrays; code=self.codes[i]
        status=int(a['status'][j,i]);
        if not status:return None
        def price(field):return round(float(a[field][j,i]),2)
        return dict(code=code,name=code,open=price('open') if status==1 else 0.,
                    high=price('high') if status==1 else 0.,low=price('low') if status==1 else 0.,
                    close=price('close'),preclose=price('preclose'),volume=float(a['volume'][j,i]) if status==1 else 0.,
                    st=bool(a['st'][j,i]),tradable=status==1,
                    upper_limit=price('up_limit') if np.isfinite(a['up_limit'][j,i]) else None,
                    lower_limit=price('down_limit') if np.isfinite(a['down_limit'][j,i]) else None)

    def daily(self,day,codes=None):
        if day in self.manifest:
            raw=json.loads(gzip.decompress((ROOT/self.manifest[day]['path']).read_bytes()))
            output={}
            for r in raw:
                c=r['code'].split('.')[-1]
                if not is_sh_sz_a_share(r['code']) or (codes is not None and c not in codes):continue
                try:
                    o,h,l,p,pre,v=(float(r[k] or 0) for k in ('open','high','low','close','preclose','volume'))
                except (ValueError,TypeError):continue
                if p<=0 or pre<=0:continue
                active=r['tradestatus']=='1'
                if active and not (0<l<=min(o,p)<=max(o,p)<=h and v>0):continue
                if not active and v!=0:continue
                output[c]=dict(code=c,name=c,open=o,high=h,low=l,close=p,preclose=pre,volume=v,st=r['isST']=='1',tradable=active)
            return output
        j=self.day_index[day]
        ids=np.flatnonzero(self.arrays['status'][j]) if codes is None else [self.index[c] for c in codes if c in self.index]
        output={self.codes[i]: r for i in ids if (r:=self.row(j,i)) is not None}
        halt=self.halts.get(day)
        if halt and halt['code'] not in output and (codes is None or halt['code'] in codes):
            code=halt['code'];prior=self.daily(halt['prior_day'],{code})[code]
            output[code]={**prior,'open':0.,'high':0.,'low':0.,'volume':0.,'preclose':prior['close'],'tradable':False}
        return output

    def listed(self,day,code):
        i=self.index.get(code)
        return None if i is None or day not in self.day_index else bool(self.arrays['listed'][self.day_index[day],i])


def write(path,data):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+'\n');tmp.replace(path)


def scan(market):
    history={};prior=set();recs=[];audits=[];breadth={};scope=defaultdict(set)
    intervals=pd.read_csv(OUT/'concept-intervals-clean.csv',dtype=str)
    intervals=intervals[~intervals.concept_name.isin(SPEC['exclude_concepts'])].copy()
    intervals['stock']=intervals.stock_code.str[:6]
    intervals=intervals[intervals.stock_code.str.endswith(('.XSHG','.XSHE'))]
    groups={name:g for name,g in intervals.groupby('concept_code')}
    days=[day for day in market.dates if SPEC['warmup_start']<=day<=SPEC['concept_cutoff']]
    next_days=dict(zip(days,days[1:])); prev=None
    for n,day in enumerate(days):
        daily=market.daily(day)
        append_completed(history,dt.date.fromisoformat(day),daily)
        # All shape lookbacks are <=41; keep a buffer for rank/ATR and limit tails.
        for bars in history.values():
            if len(bars)>65:del bars[:-65]
        if day<SPEC['signal_start']:
            prev=day;continue
        pools=[];candidates=[];scope_day=dict(total=0,complete=0,passed=0,missing_quotes=0,history_gaps=0)
        for code,group in groups.items():
            hit=group[(group.in_date<=day)&(group.out_date>=day)]
            members=sorted(set(hit.stock))
            if not members:continue
            # Remove explicitly not-listed securities only. Keep unknown symbols
            # in the pool so completeness checks catch their missing history.
            members=[c for c in members if market.listed(day,c) is not False]
            if not members:continue
            scope_day['total']+=1;name=hit.concept_name.iloc[0]
            pool=dict(name=name,members=members,count=len(members),complete=True,verified_codes=members)
            audit,picks=screen(pool,daily,history,prior,set())
            if audit.get('complete'):
                scope_day['complete']+=1
                if audit.get('valid'):
                    breadth[(day,name)]=dict(up=audit['up'],valid=audit['valid'],previous=prev,member_codes=members)
                if audit.get('history_gaps'):scope_day['history_gaps']+=1
                if audit.get('passes'):scope_day['passed']+=1
            else:scope_day['missing_quotes']+=1
            pools.append(audit);candidates.extend(picks)
        selected=choose(candidates)
        if day in next_days:
            for rank,pick in enumerate(selected,1):
                code=pick['code'];pool=pick['pool'];support=next(a for a in pools if a['name']==pool)
                recs.append(dict(id=f'{day}-{code}',code=code,name=code,signal_date=day,target_session=next_days[day],rank=rank,
                    source_report=pool,publication_too_late=False,explicit_publication=None,
                    heat=heat_profile(support['up']/support['valid'],support['valid'],len(support['strong'])-int(code in support['strong'])),
                    route=pick['article_entry']['routes'][0]['id'], pool=pool))
                prior.add(code)
        audits.append(dict(date=day,market_rows=len(daily),pools=scope_day,candidates=[x['code'] for x in selected]))
        if n%25==0:print(day,'sessions',len(audits),'recs',len(recs),'scope',scope_day,flush=True)
        prev=day
    # Retain breadth only for held/recommended stocks, avoiding public raw member output.
    bread={rec['id']:{d:Breadth(name,v['up'],v['valid'],v['previous']) for (d,name),v in breadth.items()
               if name==rec['pool'] and d>=rec['target_session'] and rec['code'] in v['member_codes']} for rec in recs}
    write(OUT/'proxy-recommendations.json',recs);write(OUT/'proxy-scan-audit.json',audits)
    write(OUT/'proxy-breadth.json',{k:{d:vars(b) for d,b in v.items()} for k,v in bread.items()})
    print('Scan complete',len(audits),'sessions',len(recs),'signals',flush=True)
    return recs,bread


def shift_month(day,months):
    year,month=map(int,day.split('-')[:2]);i=year*12+month-1+months;y,m=divmod(i,12)
    return f'{y:04d}-{m+1:02d}-01'


def dividend_tax(position, quantity, day):
    entry=dt.date.fromisoformat(position['entry_date']);sale=dt.date.fromisoformat(day)
    def anniversary(months):
        index=entry.year*12+entry.month-1+months;y,m=divmod(index,12);m+=1
        return dt.date(y,m,min(entry.day,calendar.monthrange(y,m)[1]))
    rate=.20 if sale<=anniversary(1) else .10 if sale<=anniversary(12) else 0.
    return quantity*position['cash_dividend_per_share']*rate


def run_windows(market,recs,breadth):
    dates=[d for d in market.dates if d<=SPEC['concept_cutoff']]
    codes=set(r['code'] for r in recs)
    rows={day:market.daily(day,codes) for day in dates}; results=[]; training=[]; trades=[]; missing=[]
    dividends={};stock_multipliers={}
    for fact in FACTS.get('dividends',[]):
        day,code=fact['date'],fact['code']; previous=dates[dates.index(day)-1]
        before=rows[previous].get(code);after=rows[day].get(code)
        multiplier=fact.get('stock_multiplier',1.)
        if before and after and abs((before['close']-fact['price_adjustment'])/multiplier-after['preclose'])<=.011:
            dividends[day,code]=fact['cash_per_share']
            if multiplier!=1.:stock_multipliers[day,code]=multiplier
    print('Verified event bridges',sorted(dividends),flush=True)
    labels={'v4':'第四版综合风险仓位','fixed10':'固定10%＋第四版退出','v3':'第三版两仓分批'}
    for start in SPEC['full_test_quarters']:
        train_start=shift_month(start,-SPEC['train_months']);test_end=shift_month(start,SPEC['test_months'])
        for phase,begin,end in [('train',train_start,start),('test',start,test_end)]:
            sessions=[d for d in dates if begin<=d<end]
            if not sessions:continue
            actual_start,actual_end=sessions[0],sessions[-1]
            eligible=[r for r in recs if begin<=r['signal_date'] and r['target_session']<=actual_end and r['target_session']>=actual_start]
            window_rows={day:daily for day,daily in rows.items() if day<=actual_end}
            risks=[r for r in FACTS.get('risk_events',[]) if actual_start<=r['execution_day']<=actual_end]
            for key,label in labels.items():
                base=dict(fold=start,phase=phase,start=actual_start,end=actual_end,model=key,label=label,
                          classification='历史概念成员＋技术代理',signals=len(eligible),sessions=len(sessions))
                try:
                    if not eligible:result=empty_account(sessions)
                    elif key=='v3':
                        result=simulate_v3(window_rows,eligible,as_of=actual_end,two_sales_from=actual_start,theme_breadth=breadth,
                                           risk_events=risks,verified_dividends=dividends,dividend_tax=dividend_tax,verified_stock_multipliers=stock_multipliers)
                        first=result['equity'][0]['date'];result['equity']=empty_account([d for d in sessions if d<first])['equity']+result['equity']
                    else:
                        result=simulate_v4(window_rows,eligible,as_of=actual_end,start=actual_start,research_fixed_weight=.1 if key=='fixed10' else None,
                                           risk_events=risks,verified_dividends=dividends,dividend_tax=dividend_tax,verified_stock_multipliers=stock_multipliers)
                    stats=metrics(result,sessions);base.update(stats)
                    if phase=='test':trades.extend({**e,'fold':start,'model':key} for e in result['execution_log'])
                except (IncompleteReplayInput,ValueError) as exc:
                    base.update(status='incomplete',detail=str(exc),return_pct=None,win_rate_pct=None,max_drawdown_pct=None,closed=None)
                    missing.append(dict(fold=start,phase=phase,model=key,detail=str(exc)))
                (training if phase=='train' else results).append(base)
                print(start,phase,key,base.get('return_pct'),base.get('detail',''),flush=True)
    winners=[]
    for fold in SPEC['full_test_quarters']:
        arms=[r for r in training if r['fold']==fold]
        tests=[r for r in results if r['fold']==fold]
        if len(arms)==len(labels) and all(r['status']=='complete' for r in arms):
            chosen=max(arms,key=lambda r:r['return_pct']); test=next(r for r in tests if r['model']==chosen['model'])
            winners.append(dict(fold=fold,chosen=chosen['model'],train_return_pct=chosen['return_pct'],test_return_pct=test['return_pct'],test_status=test['status']))
    summary=[]
    for key,label in labels.items():
        complete=[r for r in results if r['model']==key and r['status']=='complete']
        if not complete:continue
        closed=sum(r['closed'] for r in complete);wins=sum(r['wins'] for r in complete)
        summary.append(dict(id=key,label=label,complete_windows=len(complete),positive_windows=sum(r['return_pct']>0 for r in complete),
                            mean_return_pct=sum(r['return_pct'] for r in complete)/len(complete),
                            chained_reset_return_pct=100*(math.prod(1+r['return_pct']/100 for r in complete)-1) if len(complete)==len(SPEC['full_test_quarters']) else None,
                            closed=closed,wins=wins,win_rate_pct=100*wins/closed if closed else None,
                            worst_drawdown_pct=min(r['max_drawdown_pct'] for r in complete)))
    write(OUT/'rolling-summary.json',dict(as_of=SPEC['concept_cutoff'],classification=SPEC['classification'],windows=results,training=training,training_winners=winners,errors=missing,summary=summary,
          verified_dividend_events=[list(key) for key in dividends]))
    write(OUT/'rolling-trades.json',trades)


if __name__=='__main__':
    market=Market()
    if '--reuse-scan' in sys.argv:
        recs=json.loads((OUT/'proxy-recommendations.json').read_text())
        breadth={k:{d:Breadth(**b) for d,b in r.items()} for k,r in json.loads((OUT/'proxy-breadth.json').read_text()).items()}
    else:recs,breadth=scan(market)
    run_windows(market,recs,breadth)
