"""Read the verified Qlib archive without extracting code or financial files.

Unadjusted OHLCV, historical ST intervals and explicit daily price limits are
retained. Prior close is reconstructed from the preceding raw observation and
adj-factor ratio, then reconciled to published limits for ordinary sessions.
Rows without a defensible basis stay unavailable. BaoStock overlap is audited.
"""
from pathlib import Path
import csv
import io
import json
import math
import gzip
import hashlib
import zipfile
import numpy as np

OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[1]
START='2023-10-01'; END='2026-09-30'
FIELDS=('open','high','low','close','volume','factor','up_limit','down_limit')


def eligible(symbol):
    return ((symbol.endswith('.SH') and symbol.startswith(('60','688'))) or
            (symbol.endswith('.SZ') and symbol.startswith(('00','30')))) and len(symbol)==9


def interval_table(archive, name):
    lines=archive.read('cn_data/instruments/'+name+'.txt').decode('utf-8-sig').splitlines()
    return [line.split() for line in lines if line.strip()]


def read_feature(archive, symbol, field, left, right):
    name=f'cn_data/features/{symbol}/{field}.day.bin'
    result=np.full(right-left+1,np.nan,dtype=np.float32)
    try: raw=archive.read(name)
    except KeyError: return result
    values=np.frombuffer(raw,dtype='<f4'); start=int(values[0]); data=values[1:]
    begin=max(left,start); end=min(right+1,start+len(data))
    if begin<end:result[begin-left:end-left]=data[begin-start:end-start]
    return result


def cents(value):
    return np.floor(value*100+.50000001)/100


def ordinary_basis(previous, factor, previous_factor, upper, lower, rate):
    if not all(math.isfinite(x) and x>0 for x in (previous,factor,previous_factor,upper,lower)):
        return None
    estimate=round(previous*previous_factor/factor,2)
    if estimate<=0:return None
    # Explicit price-band rounding verifies the reconstructed exchange basis.
    options=[round(estimate+diff,2) for diff in (0,-.01,.01,-.02,.02)]
    matches=[p for p in options if p>0 and abs(float(cents(p*(1+rate)))-upper)<.006 and abs(float(cents(p*(1-rate)))-lower)<.006]
    if len(set(matches))==1:return matches[0]
    if len(matches)>1 and estimate in matches:return estimate
    # The midpoint of ordinary symmetric bands can also confirm an ex-rights basis.
    middle=round((float(upper)+float(lower))/2,2)
    options=[round(middle+diff,2) for diff in (0,-.01,.01)]
    matches=[p for p in options if p>0 and abs(float(cents(p*(1+rate)))-upper)<.006 and abs(float(cents(p*(1-rate)))-lower)<.006]
    if len(set(matches))==1 and abs(matches[0]-estimate)<=.03:return matches[0]
    return None


def main():
    with zipfile.ZipFile(OUT/'cn_data.zip') as arc:
        full_dates=arc.read('cn_data/calendars/day.txt').decode().splitlines()
        dates=[d for d in full_dates if START<=d<=END]; left=full_dates.index(dates[0]); right=full_dates.index(dates[-1])
        meta=list(csv.DictReader(io.StringIO(arc.read('cn_data/stock_basic.csv').decode('utf-8-sig'))))
        print('stock basic columns',list(meta[0]),'calendar',dates[0],dates[-1],len(dates),flush=True)
        all_intervals=interval_table(arc,'all'); st_intervals=interval_table(arc,'st')
        print('all interval format',all_intervals[:2],'ST interval format',st_intervals[:2],flush=True)
        symbols=sorted({path.split('/')[2] for path in arc.namelist() if path.startswith('cn_data/features/') and path.endswith('/close.day.bin') and eligible(path.split('/')[2])})
        idx={s:i for i,s in enumerate(symbols)}; shape=(len(dates),len(symbols))
        matrices={f:np.full(shape,np.nan,dtype=np.float32) for f in FIELDS}
        st=np.zeros(shape,dtype=bool); listed=np.zeros(shape,dtype=bool)
        for values,target in ((all_intervals,listed),(st_intervals,st)):
            for symbol,begin,end,*_ in values:
                if symbol not in idx:continue
                active=(np.array(dates)>=begin[:10])&(np.array(dates)<=end[:10]);target[active,idx[symbol]]=True
        for i,s in enumerate(symbols):
            for field in FIELDS:
                matrices[field][:,i]=read_feature(arc,s,field,left,right)
            if i%1000==0: print('Loaded securities',i,'/',len(symbols),flush=True)
    # Determine the archive's volume units against genuine BaoStock overlap.
    checks=[]; sources_file=OUT/'daily-manifest.json'; manifest=json.loads(sources_file.read_text())
    for day in ('2026-05-06','2026-06-01','2026-07-15','2026-08-10','2026-09-15'):
        if day not in manifest['nodes'] or day not in dates:continue
        raw=json.loads(gzip.decompress((ROOT/manifest['nodes'][day]['path']).read_bytes())); j=dates.index(day)
        for row in raw:
            if row['tradestatus']!='1' or not row['code'].startswith(('sh.60','sh.688','sz.00','sz.30')):continue
            exchange,code=row['code'].split('.'); symbol=code+'.'+exchange.upper()
            i=idx.get(symbol)
            if i is None:continue
            obs={f:float(matrices[f][j,i]) for f in ('open','high','low','close','volume')}
            if not all(math.isfinite(v) and v>0 for v in obs.values()):continue
            checks.append(dict(date=day,symbol=symbol,price_ok=all(abs(obs[f]-float(row[f]))<.011 for f in ('open','high','low','close')),
                 volume_ratio=float(row['volume'])/obs['volume'],st_ok=bool(st[j,i])==(row['isST']=='1'),
                 actual_preclose=float(row['preclose']),day_index=j,stock_index=i))
    if not checks:raise ValueError('No independent overlapping quotes')
    ratio=float(np.median([r['volume_ratio'] for r in checks])); scale=round(ratio)
    price_ok=sum(r['price_ok'] for r in checks); st_ok=sum(r['st_ok'] for r in checks)
    print('Overlap',len(checks),'raw price match',price_ok,'median volume ratio',ratio,'ST match',st_ok,flush=True)
    if price_ok/len(checks)<.995 or scale not in (1,100) or abs(ratio-scale)>.1 or st_ok/len(checks)<.99:
        raise ValueError('Qlib raw quote or ST overlap failed')
    matrices['volume']*=scale
    o,h,l,c,v,f,up,down=(matrices[k] for k in FIELDS)
    for k in ('open','high','low','close','up_limit','down_limit'):
        matrices[k][:]=np.round(matrices[k],2)
    # Vectorized previous observed quote and factor, with explicit standard bands.
    basis=np.full(shape,np.nan,dtype=np.float32); status=np.zeros(shape,dtype=np.uint8)
    prev_c=np.full(len(symbols),np.nan); prev_f=np.full(len(symbols),np.nan)
    rates=np.array([.2 if s.startswith(('30','688')) else .1 for s in symbols]);
    valid_prices=np.isfinite(o)&np.isfinite(h)&np.isfinite(l)&np.isfinite(c)&np.isfinite(v)&(o>0)&(l>0)&(c>0)&(v>0)&(l<=np.minimum(o,c)+.0001)&(h>=np.maximum(o,c)-.0001)
    for j,day in enumerate(dates):
        good=valid_prices[j] & np.isfinite(f[j]) & (f[j]>0)
        rate=np.where(st[j] & (rates==.1),.05,rates)
        guess=np.round(prev_c*prev_f/f[j],2)
        # Fast standard-band path; handle rare rounding/rights discrepancies separately.
        exact=good & np.isfinite(guess) & (guess>0) & (np.abs(cents(guess*(1+rate))-up[j])<.006)&(np.abs(cents(guess*(1-rate))-down[j])<.006)
        basis[j,exact]=guess[exact]; status[j,exact]=1
        fallback=np.flatnonzero(good & ~exact)
        for i in fallback:
            pre=ordinary_basis(prev_c[i],f[j,i],prev_f[i],up[j,i],down[j,i],rate[i])
            if pre is not None:
                basis[j,i]=pre;status[j,i]=1
        # Preserve observed raw price/factor for subsequent sessions even when
        # this session was a nonstandard limit or lacked an identifiable basis.
        prev_c[good]=c[j,good];prev_f[good]=f[j,good]
        halt=np.isfinite(c[j])&(c[j]>0)&np.isfinite(v[j])&(v[j]==0)&np.isfinite(prev_c)&np.isfinite(prev_f)&np.isfinite(f[j])&(np.abs(f[j]-prev_f)<1e-7)
        basis[j,halt]=c[j,halt];status[j,halt]=2
    # Replace any overlap day with exact raw BaoStock in the downstream reader;
    # the Qlib array and audit preserve the independent comparison.
    preclose_matches=0;preclose_unavailable=0;preclose_mismatches=[]
    for item in checks:
        j,i=item['day_index'],item['stock_index']
        if status[j,i]==0:preclose_unavailable+=1
        elif abs(float(basis[j,i])-item['actual_preclose'])<.011:preclose_matches+=1
        else:preclose_mismatches.append([item['date'],item['symbol'],float(basis[j,i]),item['actual_preclose']])
    summary=dict(source='https://huggingface.co/datasets/joshuaxql/qlib_data',start=dates[0],end=dates[-1],sessions=len(dates),securities=len(symbols),
        observed_rows=int(valid_prices.sum()),ordinary_reconciled_rows=int((status==1).sum()),explicit_zero_volume_rows=int((status==2).sum()),
        unavailable_price_basis_rows=int((valid_prices&(status==0)).sum()),overlap_quotes=len(checks),overlap_price_matches=price_ok,
        overlap_st_matches=st_ok,volume_scale=scale,volume_matches=sum(abs(r['volume_ratio']/scale-1)<.001 for r in checks),
        overlap_preclose_total=len(checks),overlap_preclose_matches=preclose_matches,overlap_preclose_unavailable=preclose_unavailable,
        overlap_preclose_mismatches=len(preclose_mismatches),overlap_preclose_examples=preclose_mismatches[:10],
        daily=[dict(date=d,listed=int(listed[j].sum()),observed=int(valid_prices[j].sum()),usable=int((status[j]>0).sum())) for j,d in enumerate(dates)],
        classification='Historical research archive; preclose reconstructed and checked against explicit limit bands; absent bars not assumed suspended; publication vintage and complete rights cash/share details unavailable')
    np.savez_compressed(OUT/'market-arrays.npz',dates=np.array(dates),symbols=np.array(symbols),st=st,listed=listed,status=status,preclose=basis,**matrices)
    (OUT/'market-audit.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({k:v for k,v in summary.items() if k!='daily'},ensure_ascii=False,indent=2),flush=True)

if __name__=='__main__':main()
