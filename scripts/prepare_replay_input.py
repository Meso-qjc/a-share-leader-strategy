#!/usr/bin/env python3
"""Build the JSON accepted by a_share_leader --input from dated local market files.

Archive mode reads the research project's archived evidence. Download mode uses
BaoStock's documented daily and calendar APIs with a local cache. Theme lists
are supplied as dated snapshots, or captured for the current completed session.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import math
import re
import socket
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

SH = ZoneInfo("Asia/Shanghai")
MARKET = "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"


def load(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as stream:
        return json.load(stream)


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                                    allow_nan=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def date(value):
    return dt.date.fromisoformat(value).isoformat()


def eligible(code):
    return bool(re.fullmatch(r"(60|00|30)\d{4}|688\d{3}", code))


def fields(row, name, *, st, tradable):
    out = {k: float(row.get(k) or 0) for k in ("open", "high", "low", "close", "preclose", "volume")}
    if not all(math.isfinite(x) for x in out.values()) or min(out["close"], out["preclose"]) <= 0:
        return None
    if tradable:
        if out["volume"] <= 0 or not 0 < out["low"] <= min(out["open"], out["close"]) <= max(out["open"], out["close"]) <= out["high"]:
            return None
    elif out["volume"] != 0:
        return None
    return {**out, "name": name, "st": bool(st or "ST" in name.upper() or "退" in name),
            "tradable": bool(tradable)}


def bulk_row(row, names):
    if row.get("adjustflag") != "3" or row.get("isST") not in ("0", "1") or row.get("tradestatus") not in ("0", "1"):
        return None
    code = row["code"].split(".")[-1]
    return fields(row, names.get(code, code), st=row["isST"] == "1", tradable=row["tradestatus"] == "1")


def verified_members(record):
    members = record.get("codes", [])
    pages = record.get("pages", [])
    count = record.get("source_member_count", -1)
    if (record.get("complete") is not True or not members or not pages
            or len(members) != count or len(set(members)) != count
            or record.get("duplicate_count", 0) != 0
            or sum(p["rows"] for p in pages) != count
            or [p["page"] for p in pages] != list(range(1, len(pages) + 1))):
        return False
    if "raw_pages" in record:
        codes = [str(r.get("code") or r.get("symbol", "")[-6:])
                 for page in record["raw_pages"] for r in page]
        if sorted(codes) != sorted(members):
            return False
    return all(re.fullmatch(r"\d{6}", code) for code in members)


def read_pools(directory, start, end, themes):
    """Read only snapshots dated to the actual capture session."""
    pools = {}
    for path in sorted(directory.glob("*-concept-members-verified*.json")):
        day = path.name[:10]
        if not start <= day <= end:
            continue
        doc = load(path)
        if not doc.get("captured_at"):
            # Older archives may preserve the calendar date but lack a
            # timestamp independently confirming a completed close.
            continue
        stamp = dt.datetime.fromisoformat(doc["captured_at"])
        if stamp.tzinfo is None:
            continue
        stamp = stamp.astimezone(SH)
        if doc["date"] != day or stamp.date().isoformat() != day or stamp.time() < dt.time(15):
            continue
        for name, record in doc["sectors"].items():
            if themes and name not in themes:
                continue
            if not verified_members(record):
                continue
            by_name = pools.setdefault(day, {})
            item = {"name": name, "members": record["codes"], "count": record["source_member_count"],
                    "complete": True, "verified_codes": [], "node": record.get("node"),
                    "captured_at": doc["captured_at"]}
            previous = by_name.get(name)
            if previous and (previous["node"] != item["node"] or set(previous["members"]) != set(item["members"])):
                # Keep the conflicting pool visible and prevent qualification.
                item["complete"] = False
            elif previous and not previous["complete"]:
                item["complete"] = False
            by_name[name] = item
    return {day: list(items.values()) for day, items in sorted(pools.items())}


def archived_checks(research, start, end):
    """Recover business verification and actual publication from dated decisions."""
    checks, risks = {}, []
    for path in sorted(research.glob("*-final-decision.json")):
        day = path.name[:10]
        if not start <= day <= end:
            continue
        doc = load(path)
        if doc.get("trade_date") != day:
            raise ValueError(f"{path.name}: wrong decision date")
        stamp = doc.get("published_at")
        if not stamp:
            continue
        day_checks = checks.setdefault(day, {})
        for item in doc.get("conditional_candidates", []):
            assistants = item.get("verified_assisting_codes") or []
            if len(set(assistants)) < 2:
                continue
            name = item.get("industry")
            if not name:
                continue
            record = day_checks.setdefault(name, {"verified_codes": [], "published_at": stamp})
            record["verified_codes"] = sorted(set(record["verified_codes"]) |
                                              {item["quote"]["code"], *assistants})
        risk = doc.get("major_negative", {})
        target = doc.get("decision_session")
        if (risk.get("confirmed") is True and risk.get("present") is True and target and target <= end
                and dt.datetime.fromisoformat(stamp).astimezone(SH) <
                dt.datetime.fromisoformat(target + "T09:30:00+08:00")):
            risks.append({"signal_date": day, "execution_day": target, "codes": risk.get("stock_codes", []),
                          "detail": risk.get("fact_summary") or "已确认重大风险"})
    return checks, risks


def apply_checks(pools, checks):
    for day, sectors in pools.items():
        for sector in sectors:
            review = checks.get(day, {}).get(sector["name"])
            if not review:
                continue
            confirmed = set(review["verified_codes"])
            if not confirmed <= set(sector["members"]):
                raise ValueError(f"{day} {sector['name']}: verified code outside recorded membership")
            stamp = dt.datetime.fromisoformat(review["published_at"])
            if not stamp.tzinfo or stamp.astimezone(SH) < dt.datetime.fromisoformat(day + "T15:00:00+08:00"):
                raise ValueError(f"{day} {sector['name']}: invalid publication timestamp")
            # The membership must have been captured before the combined decision.
            captured = dt.datetime.fromisoformat(sector["captured_at"])
            sector["published_at"] = max(stamp, captured).isoformat()
            sector["verified_codes"] = sorted(confirmed)


def archive_rows(research, start, end, codes, cache):
    rows = {}
    prepared = research / "exit-study-2026-11-09/prepared.json.gz"
    if prepared.exists():
        archived = load(prepared)["raw_daily"]
        for day, daily in archived.items():
            if start <= day <= end:
                rows[day] = {}
                for code in codes & daily.keys():
                    row = daily[code]
                    value = fields(row, row["name"], st=row["st"], tradable=row["tradable"])
                    if value:
                        rows[day][code] = value
    for path in sorted(research.glob("*-raw-close.json")):
        day = path.name[:10]
        if not start <= day <= end:
            continue
        doc = load(path)
        if doc.get("trade_date") != day:
            raise ValueError(f"{path.name}: wrong capture date")
        records = doc["stocks"]
        if len({q["code"] for q in records}) != len(records):
            raise ValueError(f"{day}: duplicate quotes")
        daily = rows.setdefault(day, {})
        for q in records:
            code = q["code"]
            if code not in codes:
                continue
            if not q.get("timestamp"):
                continue
            stamp = dt.datetime.fromtimestamp(q["timestamp"], SH)
            if stamp.date().isoformat() != day or stamp.time() < dt.time(15):
                continue
            value = fields({**q, "close": q["price"], "preclose": q["previous_close"]},
                           q["name"], st=False, tradable=q["volume"] > 0)
            if value:
                daily.setdefault(code, value)
    # Fill only genuine missing bars from dated unadjusted batch archives.
    for path in sorted(research.glob("*bulk/*.json.gz")):
        day = path.name[:10]
        if not start <= day <= end:
            continue
        records = load(path)
        if any(r["date"] != day for r in records) or len({r["code"] for r in records}) != len(records):
            raise ValueError(f"{path.name}: invalid daily batch")
        daily = rows.setdefault(day, {})
        for row in records:
            code = row["code"].split(".")[-1]
            if code in codes and code not in daily:
                value = bulk_row(row, {})
                if value:
                    daily[code] = value
    for path in sorted(cache.glob("????-??-??.json")):
        day = path.stem
        if not start <= day <= end:
            continue
        doc = load(path)
        validate_bulk(doc, day)
        daily = rows.setdefault(day, {})
        for row in doc["bars"]:
            code = row["code"].split(".")[-1]
            if code in codes and code not in daily:
                value = bulk_row(row, doc["names"])
                if value:
                    daily[code] = value
    # A confirmed suspension has no completed trading bar. Preserve the last
    # verified valuation for the halted security, with zero volume and tradable=false.
    previous = {}
    suspended = []
    for day, daily in sorted(rows.items()):
        context = research / (day + "-context.json")
        if context.exists():
            confirmed = load(context).get("confirmed_suspended_absent_quotes", {})
            for code, fact in confirmed.items():
                if (code in codes and code not in daily and code in previous
                        and fact.get("source") and fact.get("suspended_on") == day):
                    close = previous[code]["close"]
                    daily[code] = dict(name=fact["name"], open=0, high=0, low=0, close=close,
                                       preclose=close, volume=0, tradable=False, st=previous[code]["st"])
                    suspended.append([day, code])
        previous = daily
    return rows, suspended


def result_rows(result):
    if result.error_code != "0":
        raise RuntimeError(result.error_msg)
    rows = []
    while result.next():
        rows.append(dict(zip(result.fields, result.get_row_data(), strict=True)))
    if result.error_code != "0":
        raise RuntimeError(result.error_msg)
    return rows


def download_rows(start, end, codes, cache):
    """Fetch a completed trading calendar and at most one bulk query per date."""
    try:
        import baostock as bs
    except ImportError as exc:
        raise RuntimeError("Install requirements-data.txt to use BaoStock") from exc
    socket.setdefaulttimeout(30)
    login = bs.login()
    if login.error_code != "0":
        raise RuntimeError(login.error_msg)
    try:
        calendar = result_rows(bs.query_trade_dates(start_date=start, end_date=end))
        days = [r["calendar_date"] for r in calendar if r["is_trading_day"] == "1"]
        if not days or days != sorted(set(days)):
            raise ValueError("Empty or invalid trading calendar")
        rows = {}
        for day in days:
            dest = cache / (day + ".json")
            if dest.exists():
                doc = load(dest)
            else:
                bars = result_rows(bs.query_daily_history_k_AStock(date=day))
                stocks = result_rows(bs.query_all_stock(day=day))
                names = {x["code"].split(".")[-1]: x["code_name"] for x in stocks}
                if not bars or not stocks:
                    raise RuntimeError(f"{day}: daily data not published")
                doc = {"date": day, "bars": bars, "names": names}
                validate_bulk(doc, day)
                write(dest, doc)
                time.sleep(.8)
            validate_bulk(doc, day)
            values = {}
            for row in doc["bars"]:
                code = row["code"].split(".")[-1]
                if (codes is None and eligible(code)) or (codes is not None and code in codes):
                    value = bulk_row(row, doc["names"])
                    if value:
                        values[code] = value
            rows[day] = values
        return rows, days
    finally:
        bs.logout()


def validate_bulk(doc, day):
    if (doc["date"] != day or not doc["bars"] or
            any(r["date"] != day or r.get("adjustflag") != "3" for r in doc["bars"]) or
            len({r["code"] for r in doc["bars"]}) != len(doc["bars"])):
        raise ValueError(f"{day}: incomplete, duplicate or wrong-date batch")


def get_json(endpoint, params):
    url = MARKET + endpoint
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0",
                                                "Referer": "https://finance.sina.com.cn/"})
    with urllib.request.urlopen(req, timeout=10) as response:
        return json.load(response)


def capture(args):
    """Capture membership only on its real date, after the Shanghai close."""
    now = dt.datetime.now(SH)
    if date(args.date) != now.date().isoformat() or now.weekday() >= 5 or now.time() < dt.time(15):
        raise ValueError("Capture requires the current completed exchange session")
    # BaoStock calendar verifies weekday holidays before capturing membership.
    import baostock as bs
    login = bs.login()
    if login.error_code != "0":
        raise RuntimeError(login.error_msg)
    try:
        calendar = result_rows(bs.query_trade_dates(start_date=args.date, end_date=args.date))
        if len(calendar) != 1 or calendar[0]["is_trading_day"] != "1":
            raise ValueError("Not a trading session")
    finally:
        bs.logout()
    target = args.snapshots / (args.date + "-concept-members-verified.json")
    if target.exists():
        raise FileExistsError("Existing dated snapshot preserved")
    catalog = get_json("Market_Center.getHQNodes", {})
    nodes = {}
    def walk(value):
        if not isinstance(value, list):
            return
        if len(value) >= 3 and isinstance(value[0], str) and isinstance(value[2], str):
            if value[2].startswith("chgn_"):
                nodes[value[0]] = value[2]
        for child in value:
            walk(child)
    walk(catalog)
    sectors = {}
    for name in dict.fromkeys(args.themes):
        node = nodes[name]
        total = int(get_json("Market_Center.getHQNodeStockCount", {"node": node}))
        if total <= 0:
            raise ValueError(f"{name}: invalid server count")
        members, pages = [], []
        for page in range(1, math.ceil(total / 100) + 1):
            data = get_json("Market_Center.getHQNodeData",
                            {"node": node, "page": page, "num": 100, "sort": "symbol", "asc": 1, "symbol": ""})
            if not isinstance(data, list) or len(data) != min(100, total - (page-1)*100):
                raise ValueError(f"{name}: truncated page {page}")
            members.extend(str(row.get("code") or row.get("symbol", "")[-6:]) for row in data)
            pages.append({"page": page, "rows": len(data)})
            time.sleep(.25)
        record = {"node": node, "source_member_count": total, "codes": sorted(members),
                  "pages": pages, "duplicate_count": len(members)-len(set(members)), "complete": True}
        if not verified_members(record):
            raise ValueError(f"{name}: membership count or pagination mismatch")
        sectors[name] = record
    finished = dt.datetime.now(SH)
    if finished.date() != now.date():
        raise RuntimeError("Capture crossed the session date boundary")
    write(target, {"date": args.date, "captured_at": finished.isoformat(), "sectors": sectors, "errors": []})
    print(target)


def build(args):
    start, end, signal = map(date, (args.start, args.end, args.signal_start))
    now = dt.datetime.now(SH)
    if not start < signal <= end <= now.date().isoformat() or (end == now.date().isoformat() and now.time() < dt.time(15)):
        raise ValueError("Require warm-up start < signal start <= completed end")
    research = args.archive / "output/leader/research" if args.archive else args.snapshots
    sources = args.snapshots or research
    pools = read_pools(sources, signal, end, args.themes)
    if not pools:
        raise ValueError("No dated complete membership snapshots in the specified interval")
    if args.archive:
        checks, risks = archived_checks(research, signal, end)
    else:
        checks, risks = {}, []
    if args.checks:
        review = load(args.checks)
        for day, by_pool in review.get("checks", {}).items():
            checks.setdefault(day, {}).update(by_pool)
        risks.extend(review.get("risk_events", []))
    apply_checks(pools, checks)
    codes = {code for entries in pools.values() for pool in entries for code in pool["members"] if eligible(code)}
    if not codes:
        raise ValueError("No eligible A shares")
    suspension_marks = []
    if args.archive:
        rows, suspension_marks = archive_rows(research, start, end, codes, args.cache)
        # The archive is the available dated session sequence. An explicit
        # independently sourced calendar can detect a wholly missing session.
        days = sorted(rows)
    else:
        rows, days = download_rows(start, end, codes, args.cache)
    if args.calendar:
        expected = [date(day) for day in load(args.calendar) if start <= day <= end]
        if expected != days:
            raise ValueError(f"Calendar mismatch: missing {sorted(set(expected)-set(days))}")
    if not rows or not all(rows.values()) or end not in rows or not set(pools) <= set(rows):
        raise ValueError("Missing completed daily data in selected interval")
    if sum(day < signal for day in days) < 40:
        raise ValueError("At least 40 market sessions before the first signal are needed")
    # Preserve empty dates as explicitly unknown coverage, never reuse yesterday's pools.
    pools = {day: pools.get(day, []) for day in days if day >= signal}
    risks = [r for r in risks if r["signal_date"] in pools and r["execution_day"] in rows]
    for entries in pools.values():
        for item in entries:
            item.pop("node", None)
            item.pop("captured_at", None)
    result = {"rows": {day: rows[day] for day in days}, "pools": pools,
              "initial_capital": 100000, "risk_events": risks}
    meta = {"dataset": "archived public observations" if args.archive else "BaoStock daily + dated membership",
            "start": days[0], "end": days[-1], "signal_start": signal, "days": len(days),
            "eligible_codes": len(codes), "row_count": sum(len(r) for r in rows.values()),
            "missing_pool_days": [day for day, entries in pools.items() if not entries],
            "verified_pool_days": sum(any(x["verified_codes"] for x in p) for p in pools.values()),
            "confirmed_halt_valuations": suspension_marks,
            "calendar_verified": bool(args.calendar or not args.archive),
            "missing_member_quotes": {day: {p["name"]: len({code for code in p["members"]
                                      if eligible(code)} - rows[day].keys()) for p in entries}
                                      for day, entries in pools.items()},
            "notes": ["Business review coverage is limited to dated recorded evidence.",
                      "Missing business and risk records are not proof of the absence of risks.",
                      "Missing prices are left absent. The replay engine handles incomplete pools.",
                      "Actual source data stays subject to provider terms."]}
    write(args.output, result)
    meta["sha256"] = hashlib.sha256(args.output.read_bytes()).hexdigest()
    write(args.output.with_suffix(".meta.json"), meta)
    print(f"{args.output}: {meta['days']} sessions, {meta['eligible_codes']} codes, {meta['row_count']} rows")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("capture", help="capture today's completed concept membership")
    p.add_argument("--date", required=True)
    p.add_argument("--snapshots", type=Path, required=True)
    p.add_argument("--themes", nargs="+", required=True)
    p = sub.add_parser("build", help="combine archived or downloaded daily prices with snapshots")
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--archive", type=Path, help="path of the original research project")
    source.add_argument("--download", action="store_true", help="download unadjusted BaoStock daily bars")
    p.add_argument("--snapshots", type=Path)
    p.add_argument("--checks", type=Path)
    p.add_argument("--themes", nargs="+")
    p.add_argument("--calendar", type=Path, help="JSON array of actual exchange dates")
    p.add_argument("--start", required=True)
    p.add_argument("--signal-start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--cache", type=Path, default=Path("data/cache"))
    p.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "build" and not (args.archive or args.snapshots):
        parser.error("--download requires --snapshots")
    try:
        (capture if args.command == "capture" else build)(args)
    except Exception as exc:
        parser.exit(1, f"Data preparation failed: {exc}\n")


if __name__ == "__main__":
    main()
