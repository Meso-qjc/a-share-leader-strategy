"""Post-run fixed-budget and earlier-calendar diagnostic, no parameter search."""
import json
from pathlib import Path
import replay as r

ROOT=Path(__file__).resolve().parent
SPEC=json.loads((ROOT/"diagnostics-spec.json").read_text())
r.SPEC["sizing"]["fixed10"]=SPEC["fixed_budget"]
fixed=[("fixed10",p) for p in SPEC["fixed_profiles"]]

def prepared(loader,prior):
    rows,recs,risks,dividends,sources=loader(prior)
    features=r.ma_features(rows,{v["code"] for v in recs})
    f=r.factor_features(rows,recs)
    for rec in recs:
        rec["factors"]=f.get(rec["id"])
    return rows,recs,features,risks,dividends

def run(data,window,arms,prior,**kwargs):
    out={}
    for sizing,profile in arms:
        a=r.safe(*data,window,sizing,profile,prior=prior,**kwargs)
        out[sizing+"-"+profile]=a.get("stats",a)
    return out

def main():
    prior=r.previous_module()
    out={}
    for label,loader in (("proxy",r.proxy_inputs),("formal",r.formal_inputs)):
        data=prepared(loader,prior)
        out[label]={span:run(data,r.SPEC["windows"][label+span],fixed,prior)
                    for span in ("","_early","_late")}
        if label=="formal":
            out[label]["exact_time"]=run(data,r.SPEC["windows"][label],fixed,prior,exact_time=True)
            out[label]["exact_time_locked"]=run(data,r.SPEC["windows"][label],fixed,prior,exact_time=True,locked=True)
    start,end=SPEC["older_proxy_signal_dates"]
    data=prepared(lambda prior:r.proxy_inputs(prior,start,end),prior)
    out["older_proxy"]=run(data,SPEC["older_proxy"],r.ARMS+fixed,prior)
    out["older_proxy_coverage"]={"signals":len(data[1]),"factor_complete":sum(x["factors"] is not None for x in data[1])}
    (ROOT/"diagnostics.json").write_text(json.dumps(out,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(out,ensure_ascii=False))
if __name__=="__main__":
    main()
