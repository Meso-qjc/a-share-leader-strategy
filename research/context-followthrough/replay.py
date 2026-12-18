"""Fixed research arms for breadth-aware sizing and follow-through exits."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import importlib.util
import json
import math
import os
from collections import defaultdict
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
local_project = ROOT.parents[3]
if not (local_project / "src/a_share_phase_analyzer").is_dir():
    local_project = ROOT.parents[2] / "a-share-phase-analyzer"
PROJECT = Path(os.environ.get("LEADER_RESEARCH_PROJECT", local_project)).expanduser().resolve()
RESEARCH = PROJECT / "output/leader/research"
SPEC = json.loads((ROOT / "spec.json").read_text())
ARMS = [tuple(arm) for arm in SPEC["arms"]]
PROFILES = tuple(dict.fromkeys(profile for _, profile in ARMS))
ZONE = ZoneInfo("Asia/Shanghai")


def load_base():
    path = ROOT.parent / "multifactor-weight-exit" / "replay.py"
    if not path.exists():
        path = RESEARCH / "multifactor-weight-exit-2026-12-18/replay.py"
    module_spec = importlib.util.spec_from_file_location("multifactor_base", path)
    module = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(module)
    assert module.SPEC["max_positions"] == SPEC["max_positions"]
    assert module.SPEC["cash_reserve_fraction"] == SPEC["cash_reserve_fraction"]
    module.SPEC["sizing"].update(SPEC["sizing"])
    return module


def eligible(code, name):
    return (len(code) == 6 and code.isdigit() and code.startswith(("60", "688", "00", "30"))
            and "ST" not in name.upper() and "退" not in name)


def proxy_market(study, dates, base):
    market = {}
    for day in sorted(dates):
        daily = study.rows[day]
        active = [r for code, r in daily.items() if eligible(code, r.get("name", ""))
                  and not r["st"] and base.lab.valid(r)]
        up = sum(r["close"] > r["preclose"] for r in active)
        assert active
        market[day] = dict(valid=len(active), up=up, breadth=up / len(active),
                           directory_rows=len(daily), source="frozen daily industry proxy")
    return market


def formal_market(recs, sources, base):
    market = {}
    for day in sorted({r["signal_date"] for r in recs}):
        path = RESEARCH / f"{day}-raw-close.json"
        if not path.exists():
            continue
        doc = json.loads(path.read_text())
        assert doc["trade_date"] == day
        assert doc["directory_count"] == len(set(doc["directory_codes"]))
        expected = {code for code in doc["directory_codes"] if eligible(code, "")}
        listed = [q for q in doc["stocks"] if eligible(q["code"], "")]
        if len({q["code"] for q in listed}) != len(listed) or any(q["code"] not in expected for q in listed):
            raise ValueError(f"{day}: duplicate or outside-directory quote")
        dated = [q for q in listed if q.get("timestamp") and
                 (stamp := dt.datetime.fromtimestamp(q["timestamp"], ZONE)).date().isoformat() == day
                 and stamp.hour >= 15]
        coverage = len(dated) / len(expected)
        active = [q for q in dated if eligible(q["code"], q["name"])
                  and all(isinstance(q.get(k), (int, float)) and math.isfinite(q[k]) and q[k] > 0
                          for k in ("price", "previous_close", "volume"))]
        up = sum(q["price"] > q["previous_close"] for q in active)
        market[day] = dict(valid=len(active), up=up, breadth=up / len(active) if active and coverage >= .99 else None,
                           directory_rows=len(expected), dated=len(dated), coverage=coverage,
                           missing=sorted(expected - {q["code"] for q in dated}),
                           source=str(path.relative_to(PROJECT)))
        sources.add(path)
    return market


def add_weights(factors, recs, market):
    output = {}
    for rec in recs:
        f = factors.get(rec["id"])
        m = market.get(rec["signal_date"], {})
        breadth = m.get("breadth")
        if f is None or breadth is None:
            continue
        assert 0 <= breadth <= 1
        h = rec["heat"]["heat"]
        distance_discount = f["atr_r"] / max(f["atr_r"], f["distance_to_ma17"])
        f["market_breadth"] = breadth
        f["extension_discount"] = distance_discount
        f["weights"]["market_heat"] = .1 + .4 * h * breadth
        f["weights"]["context"] = .1 + .4 * h * breadth * distance_discount
        assert .1 <= f["weights"]["context"] <= f["weights"]["market_heat"] <= .5
        output[rec["id"]] = f
    return output


def close_features(rows, codes, base):
    ma17 = base.ma_features(rows, codes)
    history = defaultdict(list)
    output = {}
    for day, daily in sorted(rows.items()):
        for code in codes:
            r = daily.get(code)
            if not r or not r["tradable"] or r["volume"] <= 0:
                continue
            series = history[code]
            if series and abs(series[-1] - r["preclose"]) > .011:
                ratio = r["preclose"] / series[-1]
                series[:] = [price * ratio for price in series]
            series.append(r["close"])
            series[:] = series[-10:]
            if (day, code) in ma17:
                assert len(series) == 10
                output[day, code] = (*ma17[day, code], sum(series) / 10)
    return output


def install_exit(base):
    ordinary = base.close_signal

    def close_signal(position, row, feature, profile, day):
        if profile in ("oneband", "twoband"):
            if position["pending"]:
                return
            position["ma17"] = feature[0]
            if feature[1]:
                position["pending"] = dict(kind="full", reason="ma17_two_closes", day=day)
                return
            gain = Decimal(str(row["close"])) / Decimal(str(position["risk_basis"])) - 1
            threshold = Decimal(str(base.lab.rate(position["code"]))) * (1 if profile == "oneband" else 2)
            if gain >= threshold:
                position["pending"] = dict(kind="full", reason=profile + "_profit", day=day)
            return
        if profile not in ("fail30", "protect30", "failprotect30"):
            ordinary(position, row, feature[:2], profile, day)
            return
        ordinary(position, row, feature[:2], "full30", day)
        if position["pending"]:
            return
        gain = float(Decimal(str(row["close"])) / Decimal(str(position["risk_basis"])) - 1)
        rate = base.lab.rate(position["code"])
        position["completed_holding_closes"] = position.get("completed_holding_closes", 0) + 1
        position["best_close_gain"] = max(position.get("best_close_gain", 0.), gain)
        position["below_entry_count"] = position.get("below_entry_count", 0) + 1 if gain < 0 else 0
        protected = position["best_close_gain"] >= rate
        position["below_profit_count"] = (position.get("below_profit_count", 0) + 1
                                           if protected and gain < rate / 2 else 0)
        fail = (position["completed_holding_closes"] >= 5 and position["best_close_gain"] < rate / 2
                and position["below_entry_count"] >= 2 and row["close"] < feature[2])
        protect = protected and position["below_profit_count"] >= 2
        if profile in ("fail30", "failprotect30") and fail:
            position["pending"] = dict(kind="full", reason="failed_followthrough", day=day)
        elif profile in ("protect30", "failprotect30") and protect:
            position["pending"] = dict(kind="full", reason="profit_band_two_closes", day=day)

    base.close_signal = close_signal


def prepared(base, rows, recs, market):
    codes = {r["code"] for r in recs}
    features = close_features(rows, codes, base)
    factors = add_weights(base.factor_features(rows, recs), recs, market)
    for rec in recs:
        rec["factors"] = factors.get(rec["id"])
    return features, factors


def run_dataset(label, base, prior, rows, recs, risks, dividends, market, sources):
    features, factors = prepared(base, rows, recs, market)
    cutoff = SPEC["windows"][label + "_early"][1]
    past = {day: daily for day, daily in rows.items() if day <= cutoff}
    past_market = {day: datum for day, datum in market.items() if day <= cutoff}
    historical = add_weights(base.factor_features(past, recs), recs, past_market)
    assert historical == {k: v for k, v in factors.items() if v["date"] <= cutoff}
    assert close_features(past, {r["code"] for r in recs}, base) == {k: v for k, v in features.items() if k[0] <= cutoff}
    details, metrics = {}, {}

    def run(window, sizing, profile, candidates=recs, **kwargs):
        return base.safe(rows, candidates, features, risks, dividends, window, sizing, profile,
                         prior=prior, **kwargs)

    windows = {name: span for name, span in SPEC["windows"].items() if name.startswith(label)}
    for name, window in windows.items():
        for sizing, profile in ARMS:
            key = sizing + "-" + profile
            result = run(window, sizing, profile)
            details[name + "/" + key] = result
            metrics.setdefault(name, {})[key] = result.get("stats", result)
        print(name, "complete", sum("return_pct" in v for v in metrics[name].values()), flush=True)

    for tag, kwargs in [("double_slippage", {"costs": replace(base.COSTS, slippage_rate=.002)}),
                        ("locked", {"locked": True})] + ([
                            ("exact_time", {"exact_time": True}),
                            ("exact_time_locked", {"exact_time": True, "locked": True})] if label == "formal" else []):
        for sizing, profile in ARMS:
            result = run(windows[label], sizing, profile, **kwargs)
            metrics.setdefault(label + "_" + tag, {})[sizing + "-" + profile] = result.get("stats", result)
    for sizing, profile in ARMS:
        key = sizing + "-" + profile
        full = details[label + "/" + key]
        early = details[label + "_early/" + key]
        if "stats" in full and "stats" in early:
            assert early["curve"] == [x for x in full["curve"] if x["date"] <= cutoff]
            assert early["events"] == [x for x in full["events"] if x["date"] <= cutoff]

    paired, exclusions = {}, {}
    for name in (label, "proxy_prior") if label == "proxy" else (label,):
        start, end = windows[name]
        tickets = []
        rejected = []
        for rec in recs:
            if not start <= rec["target_session"] <= end:
                continue
            results = {profile: run((rec["target_session"], end), "fixed50", profile,
                                    [rec], ticket=True) for profile in PROFILES}
            if any("stats" not in result or not result["positions"] for result in results.values()):
                rejected.append({"id": rec["id"], "reasons": {k: r.get("reason", r.get("skipped")) for k, r in results.items()}})
                continue
            fills = [next(e for e in r["events"] if e["action"] == "buy") for r in results.values()]
            assert all(fill == fills[0] for fill in fills)
            tickets.append({"id": rec["id"], "code": rec["code"], "name": rec["name"],
                            "results": {k: v["positions"][0] for k, v in results.items()}})
        comparisons = {}
        for profile in PROFILES:
            positions = [t["results"][profile] for t in tickets]
            closed = [p for p in positions if p["remaining"] == 0]
            changes = [p["net_pnl"] - t["results"]["full30"]["net_pnl"] for p, t in zip(positions, tickets)]
            comparisons[profile] = dict(count=len(positions), closed=len(closed), wins=sum(p["net_pnl"] > 0 for p in closed),
                                        marked_positive=sum(p["net_pnl"] > 0 for p in positions),
                                        open_losses=sum(p["remaining"] > 0 and p["net_pnl"] < 0 for p in positions),
                                        return_pct=sum(p["net_pnl"] for p in positions) / (50000 * len(positions)) * 100 if positions else None,
                                        improvement=base._money(sum(changes)), improved=sum(x > .005 for x in changes),
                                        worsened=sum(x < -.005 for x in changes), unchanged=sum(abs(x) <= .005 for x in changes))
        paired[name] = dict(metrics=comparisons, tickets=tickets)
        exclusions[name] = rejected
    return dict(metrics=metrics, details=details, matched=paired, excluded=exclusions,
                market=market, factors=factors, missing=[r["id"] for r in recs if r["id"] not in factors],
                signals=len(recs), candidate_ids=[r["id"] for r in recs],
                hashes={str(p.relative_to(PROJECT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(sources)})


def main(output_dir=ROOT, spec_path=ROOT / "spec.json"):
    base = load_base()
    prior = base.previous_module()
    install_exit(base)
    grid, study = prior.load_grid()
    prior.load_grid = lambda: (grid, study)
    rows, recs, risks, dividends, sources = base.proxy_inputs(prior, "2026-07-14", "2026-11-06")
    market = proxy_market(study, {r["signal_date"] for r in recs}, base)
    proxy = run_dataset("proxy", base, prior, rows, recs, risks, dividends, market, sources)
    del study, rows
    prior.END = SPEC["windows"]["formal"][1]
    rows, recs, risks, dividends, sources = base.formal_inputs(prior)
    market = formal_market(recs, sources, base)
    formal = run_dataset("formal", base, prior, rows, recs, risks, dividends, market, sources)
    output_dir.mkdir(parents=True, exist_ok=True)
    result = {"spec_sha256": hashlib.sha256(spec_path.read_bytes()).hexdigest(), "proxy": proxy, "formal": formal}
    (output_dir / "results.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    summary = {key: {"metrics": v["metrics"], "matched": {w: val["metrics"] for w, val in v["matched"].items()},
                     "missing": v["missing"], "signals": v["signals"]} for key, v in (("proxy", proxy), ("formal", formal))}
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    with (output_dir / "trades.csv").open("w", encoding="utf-8-sig", newline="") as f:
        keys = ["window", "arm", "id", "code", "name", "signal_date", "entry_date", "entry_price", "initial_quantity",
                "target_weight", "actual_weight", "exit_date", "remaining", "net_pnl", "return_pct", "sales"]
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        for dataset in (proxy, formal):
            for key, run in dataset["details"].items():
                window, arm = key.split("/")
                for p in run.get("positions", []):
                    writer.writerow({"window": window, "arm": arm, **{k: p[k] for k in keys[2:]}})
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
