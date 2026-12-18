#!/usr/bin/env python3
"""Export our own research records and a separate private archived-data replay.

Only the public output is suitable for committing. The local bundle contains
provider data and is deliberately written outside the public repository.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import re
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

from prepare_replay_input import archive_rows, eligible, load, verified_members, write

SH = ZoneInfo("Asia/Shanghai")
REPO = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def market_calendar(start, end):
    # Exchange 2026 notices linked in the exported manifest. This archive
    # begins after the May holiday and ends before the end of 2026.
    assert "2026-05-06" <= start <= end <= "2026-12-31"
    recesses = [("2026-06-19","2026-06-21"),("2026-09-25","2026-09-27"),
                ("2026-10-01","2026-10-07")]
    result = []
    day = dt.date.fromisoformat(start)
    while day <= dt.date.fromisoformat(end):
        s = day.isoformat()
        if day.weekday() < 5 and not any(a <= s <= b for a,b in recesses):
            result.append(s)
        day += dt.timedelta(days=1)
    return result


def timestamp_kind(doc):
    if doc.get("published_at"):
        value = doc["published_at"]
        kind = "published"
    elif doc.get("generated_at"):
        value = doc["generated_at"]
        kind = "generated_proxy"
    else:
        return None, "unavailable"
    stamp = dt.datetime.fromisoformat(value)
    if not stamp.tzinfo:
        return value, kind + "_timezone_unconfirmed"
    return stamp.astimezone(SH).isoformat(), kind


def url_list(value):
    if isinstance(value, str):
        return [value] if value.startswith(("http://","https://")) else []
    if isinstance(value, list):
        return [url for v in value for url in url_list(v)]
    return []


def own_candidate(day, rank, item, doc):
    quote = item.get("quote",item)
    code = quote["code"]
    assert eligible(code), code
    early = doc.get("company_theme_verification",{}).get(code,{})
    sources = []
    for f in ("theme_source_urls","verified_business_sources","risk_source_urls"):
        sources.extend(url_list(item.get(f)))
        sources.extend(url_list(early.get(f)))
    sources.extend(url_list(early.get("risk_sources")))
    assist = {}
    for obj in item.get("verified_assists") or []:
        if isinstance(obj,dict) and eligible(str(obj.get("code",""))):
            key = obj["code"]
            assist[key] = {"code":key, **{k:obj[k] for k in ("name","role") if isinstance(obj.get(k),str)}}
            links = url_list(obj.get("source_url"))+url_list(obj.get("source_urls"))
            if links:
                assist[key]["source_urls"] = list(dict.fromkeys(links))
    for c in list(item.get("verified_assisting_codes") or [])+list(early.get("specific_assistants") or []):
        if eligible(c) and c != code:
            assist.setdefault(c,{"code":c})
    assist.pop(code,None)
    gate = item.get("article_entry") or {}
    routes = [{k:entry[k] for k in ("id","clauses","label","priority") if k in entry}
              for entry in gate.get("routes",[]) if isinstance(entry,dict)]
    return {"id":f"{day}-{code}","rank":rank,"quote":{"code":code,"name":quote["name"]},
            "industry":item.get("industry"),"theme":item.get("theme"),"entry_routes":routes,
            "verified_business":item.get("verified_theme") or item.get("business_theme") or early.get("theme"),
            "verified_assists":list(assist.values()),"source_urls":list(dict.fromkeys(sources)),
            "known_risk_disclosures":[x for x in (item.get("known_risk_disclosures") or []) if isinstance(x,str)],
            "risk_judgment":item.get("risk_judgment")}


def decisions(project, dates, next_days):
    research = project/"output/leader/research"
    review = project/"output/leader/review"
    by_day = {}
    for path in sorted(list(review.glob("*-close-for-*.json"))+list(research.glob("*-final-decision.json"))):
        day=path.name[:10]
        if day not in dates:
            continue
        doc=load(path)
        assert doc.get("trade_date",day)==day and day not in by_day
        by_day[day]=(path,doc)
    records=[]; checks={}; risks=[]; flat=[]
    for day in dates:
        target=next_days[day]
        if day not in by_day:
            md=list(review.glob(f"{day}-close-for-*.md"))
            zero=bool(md and any(t in md[0].read_text() for t in ("正式条件候选 0 只","正式条件候选0只","正式候选 0 只")))
            records.append({"trade_date":day,"decision_session":target,"published_at":None,"generated_at":None,
                            "time_kind":"unavailable","archive_status":"zero_candidate_markdown" if zero else "missing_report",
                            "source_file":md[0].name if md else None,"source_sha256":sha(md[0]) if md else None,
                            "conditional_candidates":[] if zero else None})
            continue
        path,doc=by_day[day]; t,kind=timestamp_kind(doc)
        stored_target=doc.get("target_session") or doc.get("decision_session") or target
        assert stored_target==target,(day,stored_target,target)
        picks=[own_candidate(day,i,c,doc) for i,c in enumerate(doc.get("conditional_candidates",[]),1)]
        late=(dt.datetime.fromisoformat(t)>=dt.datetime.fromisoformat(target+"T09:30:00+08:00")) if t and not kind.endswith("unconfirmed") else None
        records.append({"trade_date":day,"decision_session":target,"published_at":t if kind=="published" else None,
                        "generated_at":doc.get("generated_at"),"time_kind":kind,
                        "publication_too_late":late,"archive_status":"formal_candidate_record" if picks else "zero_candidate_json",
                        "original_status":doc.get("status",doc.get("qualification_status")),
                        "source_file":path.name,"source_sha256":sha(path),"conditional_candidates":picks})
        for pick in picks:
            code=pick["quote"]["code"]; industry=pick["industry"]
            flat.append({"id":pick["id"],"code":code,"name":pick["quote"]["name"],"signal_date":day,
                        "target_session":target,"rank":pick["rank"],"source_report":str(path.relative_to(project)),
                        "publication_too_late":bool(late)})
            if industry and kind=="published" and len(pick["verified_assists"])>=2:
                entry=checks.setdefault(day,{}).setdefault(industry,{"verified_codes":[],"published_at":t,"source_urls":[]})
                entry["verified_codes"]=sorted(set(entry["verified_codes"])|{code}|{a["code"] for a in pick["verified_assists"]})
                entry["source_urls"]=list(dict.fromkeys(entry["source_urls"]+pick["source_urls"]+
                    [u for a in pick["verified_assists"] for u in a.get("source_urls",[])]))
        risk=doc.get("major_negative")
        if isinstance(risk,dict) and risk.get("confirmed") is True and risk.get("present") is True and kind=="published":
            effective=target
            if late:
                effective=next((d for d in next_days if d>t[:10]),None)
            if effective:
                risks.append({"signal_date":day,"execution_day":effective,"codes":risk.get("stock_codes",[]),
                              "detail":risk.get("fact_summary") or "已确认重大风险"})
    return records, checks, risks, flat


def snapshot_inventory(research, dates):
    local=[]; selected={}; counts=defaultdict(list)
    for path in sorted(research.glob("*-concept-members-verified*.json")):
        day=path.name[:10]
        if day not in dates:
            continue
        doc=load(path); stamp=doc.get("captured_at")
        dated=False
        if stamp:
            time=dt.datetime.fromisoformat(stamp)
            dated=bool(time.tzinfo and time.astimezone(SH).date().isoformat()==day and time.astimezone(SH).time()>=dt.time(15))
        assert doc["date"]==day
        records={}
        for name,entry in doc.get("sectors",{}).items():
            codes=entry.get("codes",[]);n=entry.get("source_member_count")
            valid=bool(dated and verified_members(entry))
            records[name]={"node":entry.get("node"),"codes":codes,"source_member_count":n,
                           "complete":valid,"pages":entry.get("pages",[]),"duplicate_count":entry.get("duplicate_count")}
            if valid:
                pool={"name":name,"members":codes,"count":n,"complete":True,"verified_codes":[],
                      "captured_at":stamp,"node":entry.get("node")}
                old=selected.setdefault(day,{}).get(name)
                if old and (old["node"]!=pool["node"] or set(old["members"])!=set(codes) or not old["complete"]):
                    pool["complete"]=False
                selected[day][name]=pool
        record={"date":day,"captured_at":stamp,"dated_close_verified":dated,"source_file":path.name,
                "source_sha256":sha(path),"sectors":records}
        local.append(record)
        counts[day].append({"source_file":path.name,"captured_at":stamp,"source_sha256":record["source_sha256"],
                            "pool_count":len(records),"complete_dated_pools":sum(x["complete"] for x in records.values())})
    return local,selected,counts


def summary_item(name,item):
    if item.get("support"):
        s=item["support"]
        valid=s.get("member_valid")
        up=s.get("up_count")
        if up is None and valid is not None and s.get("up_ratio") is not None:
            up=round(valid*s["up_ratio"])
        return {"name":name,"valid":valid,"up":up,"strong":s.get("strong_count"),
                "limit_up":s.get("limit_count"),"one_price":s.get("one_price_count"),
                "negative":s.get("negative_peer_count"),"history_complete":item.get("history_complete"),
                "history_attempted":item.get("history_attempted")}
    def value(*keys):
        return next((item[k] for k in keys if item.get(k) is not None),None)
    return {"name":name,"valid":value("valid","valid_members"),"up":value("up","up_count"),
            "strong":value("strong","strong_count"),"limit_up":value("limits","limit_up","limit_count"),
            "one_price":value("one_price","one_price_count"),"negative":value("negative","serious_negative","negative_count"),
            "history_complete":value("history_complete","daily_complete"),
            "history_attempted":value("history_attempted","daily_attempted")}


def pool_summaries(research, dates, selected, counts):
    result=[]
    for day in dates:
        pools=selected.get(day,{})
        source=None; stats=[]
        for path in [research/f"{day}-pool-audit.json",research/f"{day}-strict-concepts-verified-close.json"]:
            if not path.exists():
                continue
            d=load(path)
            if d.get("trade_date",d.get("date"))!=day:
                continue
            entries=d.get("pools",d.get("sectors",d.get("covered_concepts",[])))
            if not isinstance(entries,list):
                continue
            values=[]
            for item in entries:
                if isinstance(item,dict) and isinstance(item.get("name"),str):
                    values.append(summary_item(item["name"],item))
            if values and any(v["valid"] is not None for v in values):
                stats=values;source=path.name;break
        result.append({"trade_date":day,"membership_source_files":counts.get(day,[]),
                       "complete_pool_count":sum(p["complete"] for p in pools.values()),
                       "conflicting_pool_count":sum(not p["complete"] for p in pools.values()),
                       "pool_summaries":stats,"summary_source":source})
    return result


def simulation_records(project,end):
    d=load(project/f"output/leader/paper/{end}-ma17-paper.json")
    keys=("date","time","time_basis","action","code","name","position_id","sleeve","quantity","price","fees",
          "gross_outlay","net_proceeds","signal_date","reason","intended_quantity")
    events=[{k:e[k] for k in keys if k in e} for e in d["execution_log"]]
    curve=[{k:e[k] for k in ("date","cash","market_value","equity","return_pct","held_codes") if k in e} for e in d["equity"]]
    return {"simulation_only":True,"as_of":end,"initial_capital":d["initial_capital"],
            "policy_id":d.get("policy_id"),"history_classification":d.get("history_classification"),
            "cost_assumptions":d["cost_assumptions"],"fees":d["fees"],"execution_log":events,"equity":curve,
            "total_assets":d["total_assets"],"portfolio_return_pct":d["portfolio_return_pct"]}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive",type=Path,required=True)
    parser.add_argument("--public-out",type=Path,required=True)
    parser.add_argument("--local-out",type=Path,required=True)
    parser.add_argument("--start",default="2026-05-06")
    parser.add_argument("--signal-start",default="2026-10-20")
    parser.add_argument("--end",default="2026-12-17")
    args=parser.parse_args()
    project=args.archive.resolve(); research=project/"output/leader/research"
    pub=args.public_out.resolve(); local=args.local_out.resolve()
    if local.is_relative_to(REPO) or local==pub:
        raise ValueError("Provider data must be kept outside the public repository")
    days=market_calendar(args.start,args.end)
    following=market_calendar(args.start,(dt.date.fromisoformat(args.end)+dt.timedelta(days=7)).isoformat())
    signal_days=[d for d in days if d>=args.signal_start]
    recs,checks,risks,flat=decisions(project,signal_days,dict(zip(following,following[1:])))
    local_snapshots,selected,counts=snapshot_inventory(research,signal_days)
    sums=pool_summaries(research,signal_days,selected,counts)
    # Actual historical data only; older raw frames are used for warm-up.
    prepared=load(research/"exit-study-2026-11-09/prepared.json.gz")["raw_daily"]
    codes={c for day,daily in prepared.items() if args.start<=day<=args.end for c in daily if eligible(c)}
    del prepared
    for path in sorted(research.glob("*-raw-close.json")):
        if args.start<=path.name[:10]<=args.end:
            codes.update(q["code"] for q in load(path)["stocks"] if eligible(q["code"]))
    rows,halts=archive_rows(research,args.start,args.end,codes,
                           research/"replay-share-2026-12-16/bulk-cache")
    if sorted(rows)!=days:
        raise ValueError(f"Missing completed sessions: {sorted(set(days)-rows.keys())}; unexpected {sorted(rows.keys()-set(days))}")
    # Complete source member lists are available only in the local output.
    # A conflicting list remains visible with complete=false.
    rejected_checks=[]
    for day,by_pool in selected.items():
        for name,pool in by_pool.items():
            review=checks.get(day,{}).get(name)
            if review and pool["complete"]:
                if set(review["verified_codes"])<=set(pool["members"]):
                    pool["verified_codes"]=review["verified_codes"]
                    pool["published_at"]=max(dt.datetime.fromisoformat(review["published_at"]),
                                             dt.datetime.fromisoformat(pool["captured_at"])).isoformat()
                else:
                    rejected_checks.append([day,name])
            pool.pop("captured_at");pool.pop("node")
    pools={day:list(selected.get(day,{}).values()) for day in signal_days}
    # Only directly attributable, independently calculated breadth values are
    # exported publicly, never the supplier's underlying member sequences.
    import sys
    sys.path.insert(0,str(project/"src"))
    from a_share_phase_analyzer.leader_tail_exit import load_verified_breadth
    breadth,_=load_verified_breadth(project,rows,flat,start=args.signal_start,end=args.end)
    breadth_json={key:{day:vars(bar) for day,bar in value.items()} for key,value in breadth.items()}
    state=simulation_records(project,args.end)
    rec_payload={"as_of":args.end,"calendar_start":args.start,"signal_start":args.signal_start,
                 "decisions":recs,"risk_events":risks,
                 "time_policy":"published is an actual timestamp; generated_proxy or unavailable is never treated as an actual publication"}
    public_summary={"as_of":args.end,"calendar_start":days[0],"signal_start":args.signal_start,
                    "calendar_days":len(days),"signal_days":len(signal_days),"row_count":sum(len(x) for x in rows.values()),
                    "eligible_codes":len(set().union(*(x.keys() for x in rows.values()))),
                    "candidate_count":sum(len(x["conditional_candidates"] or []) for x in recs),
                    "decision_archive_status":dict(Counter(x["archive_status"] for x in recs)),
                    "missing_report_days":[x["trade_date"] for x in recs if x["archive_status"]=="missing_report"],
                    "dated_snapshot_days":sum(bool(x["complete_pool_count"]) for x in sums),
                    "snapshot_files":len(local_snapshots),"verified_pool_observations":sum(x["complete_pool_count"] for x in sums),
                    "summary_days":sum(bool(x["pool_summaries"]) for x in sums),
                    "no_complete_pool_days":[x["trade_date"] for x in sums if not x["complete_pool_count"]],
                    "conflicting_pool_observations":sum(x["conflicting_pool_count"] for x in sums),
                    "business_check_days":len(checks),"paper_execution_events":len(state["execution_log"]),
                    "restricted_raw_data_location":"local only; see provider terms and README",
                    "calendar_sources":["https://www.sse.com.cn/disclosure/dealinstruc/closed/c/c_20251222_10802510.shtml",
                                      "https://www.szse.cn/disclosure/notice/general/t20251222_618087.html"]}
    pub.mkdir(parents=True,exist_ok=True);local.mkdir(parents=True,exist_ok=True)
    for name,obj in (("recommendations.json",rec_payload),("verified-business.json",{"checks":checks,"risk_events":risks}),
                     ("topic-audits.json",{"days":sums}),("calendar.json",days),("paper-simulation.json",state),
                     ("verified-theme-breadth.json",breadth_json),("manifest.json",public_summary)):
        write(pub/name,obj)
    payload={"rows":rows,"pools":pools,"initial_capital":100000,
             "risk_events":[r for r in risks if r["signal_date"] in pools and r["execution_day"] in rows]}
    write(local/"input.json",payload)
    write(local/"membership-snapshots.json",{"sources":local_snapshots})
    write(local/"input.meta.json",public_summary|{"sha256":sha(local/"input.json"),"confirmed_halt_valuations":halts,
        "business_checks_not_matched":rejected_checks,
        "missing_member_quotes":{day:{p["name"]:len({c for c in p["members"] if eligible(c)}-rows[day].keys()) for p in ps} for day,ps in pools.items()}})
    for name in ("recommendations.json","verified-business.json","topic-audits.json","calendar.json","paper-simulation.json","verified-theme-breadth.json","manifest.json"):
        (local/name).write_bytes((pub/name).read_bytes())
    with zipfile.ZipFile(local/"historical-replay-private.zip","w",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for name in ("input.json","input.meta.json","membership-snapshots.json","recommendations.json","verified-business.json","topic-audits.json","calendar.json","paper-simulation.json","verified-theme-breadth.json","manifest.json"):
            z.write(local/name,name)
    print(json.dumps(public_summary,ensure_ascii=False))


if __name__=="__main__":
    main()
