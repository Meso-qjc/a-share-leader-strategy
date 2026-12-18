#!/usr/bin/env python3
"""Replay actual archived formal recommendations using locally obtained prices.

The historical recommendation universe is fixed, allowing a like-for-like exit
comparison. This script does not regenerate whole-market historical selections.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from prepare_replay_input import download_rows, load, write
from a_share_leader.paper import simulate
from a_share_leader.tail_exit import Breadth

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ARCHIVE = ROOT/"data/historical-replay"


def recommendations(archive, end, legacy):
    records = []
    excluded = []
    for day in archive["decisions"]:
        if day["decision_session"]>end:
            continue
        for c in day["conditional_candidates"] or []:
            code = c["quote"]["code"]
            timely = day["time_kind"]=="published" or (legacy and day["time_kind"] in ("generated_proxy","unavailable"))
            if not timely:
                excluded.append({"id":c["id"],"reason":"no documented actual publication time"})
            records.append({"id":c["id"],"code":code,"name":c["quote"]["name"],
                            "rank":c["rank"],"signal_date":day["trade_date"],
                            "target_session":day["decision_session"],"source_report":day["source_file"],
                            "publication_too_late":not timely or day.get("publication_too_late") is True})
    return records,excluded


def build(args):
    archive=load(args.archive/"recommendations.json")
    recs,excluded=recommendations(archive,args.end,args.include_legacy)
    dates=[d for d in load(args.archive/"calendar.json") if args.start<=d<=args.end]
    if not dates or dates[-1]!=args.end or sum(day<archive["signal_start"] for day in dates)<40:
        raise ValueError("需要以档案日历为准，并在首次信号日前保留至少40个交易日")
    if args.download:
        codes={r["code"] for r in recs}
        for day in archive["decisions"]:
            for item in day["conditional_candidates"] or []:
                codes.update(a["code"] for a in item["verified_assists"])
        rows,downloaded=download_rows(args.start,args.end,None if args.all_market else codes,args.cache)
        if downloaded!=dates:
            raise ValueError("下载的交易日历与归档日历不符")
        if args.save_rows:
            write(args.save_rows,{"rows":rows})
    else:
        data=load(args.input)
        rows=data.get("rows",data)
        rows={day:r for day,r in rows.items() if args.start<=day<=args.end}
    if sorted(rows)!=dates or not all(rows.values()):
        raise ValueError("逐日行情日期缺失或为空")
    risks=[e for e in archive["risk_events"] if e["execution_day"] in rows]
    raw_breadth=load(args.archive/"verified-theme-breadth.json")
    breadth={key:{day:Breadth(**v) for day,v in days.items() if day in rows}
             for key,days in raw_breadth.items()}
    result=simulate(rows,recs,as_of=args.end,start=archive["signal_start"],risk_events=risks,
                    theme_breadth=breadth,exit_mode=args.exit_mode)
    result["archive_scope"]="Original published conditional recommendations; no historical stock selection recomputation."
    result["archive_missing_report_days"]=[d["trade_date"] for d in archive["decisions"] if d["archive_status"]=="missing_report"]
    result["publication_exclusions"]=excluded
    result["include_legacy"]=args.include_legacy
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive",type=Path,default=DEFAULT_ARCHIVE)
    source=parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--input",type=Path,help="Existing local JSON rows or full replay-input JSON")
    source.add_argument("--download",action="store_true",help="Obtain daily history from BaoStock")
    parser.add_argument("--start",default="2026-08-10")
    parser.add_argument("--end",default="2026-12-17")
    parser.add_argument("--cache",type=Path,default=ROOT/"data/cache")
    parser.add_argument("--save-rows",type=Path)
    parser.add_argument("--all-market",action="store_true",help="Keep all eligible A-share rows when downloading")
    parser.add_argument("--include-legacy",action="store_true",help="Explicitly allow older generated-time or missing-time proxies")
    parser.add_argument("--exit-mode",choices=("ma17","hold30"),default="ma17")
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    try:
        if args.all_market and not args.download:
            raise ValueError("--all-market is only used with --download")
        result=build(args)
        write(args.output,result)
        print(json.dumps({"as_of":result["as_of"],"total_assets":result["total_assets"],
                          "portfolio_return_pct":result["portfolio_return_pct"],"metrics":result["metrics"],
                          "publication_exclusions":len(result["publication_exclusions"])},ensure_ascii=False))
    except (ValueError,RuntimeError,OSError,KeyError) as exc:
        parser.error(str(exc))


if __name__=="__main__":
    main()
