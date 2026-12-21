"""Frozen full-exit research. Reuses the prior audited portfolio simulator."""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import os
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SPEC_PATH = ROOT / "spec.json"
SPEC = json.loads(SPEC_PATH.read_text())
PROJECT = Path(os.environ.get("LEADER_RESEARCH_PROJECT", ROOT.parents[3])).expanduser().resolve()
if not (PROJECT / "src/a_share_phase_analyzer").is_dir() and "LEADER_RESEARCH_PROJECT" not in os.environ:
    PROJECT = ROOT.parents[2] / "a-share-phase-analyzer"

NEW = {"ma17_only", "band_unsealed", "halfband_giveback", "band_step", "band_atr", "band_structure", "band_distribution"}


def load_context():
    path = ROOT.parent / "context-followthrough" / "replay.py"
    if not path.exists():
        path = PROJECT / "output/leader/research/context-followthrough-2026-12-18/replay.py"
    module_spec = importlib.util.spec_from_file_location("prior_context", path)
    context = importlib.util.module_from_spec(module_spec)
    module_spec.loader.exec_module(context)
    assert context.PROJECT == PROJECT
    assert context.SPEC["windows"]["formal"][1] == SPEC["cutoff"]
    context.ARMS = [(s, p) for s in SPEC["sizing_controls"] for p in SPEC["profiles"]]
    context.PROFILES = tuple(SPEC["profiles"])
    return context


def extended_features(rows, codes, base, original_features):
    original = original_features(rows, codes, base)
    history = defaultdict(list)
    out = {}
    for day, daily in sorted(rows.items()):
        for code in codes:
            row = daily.get(code)
            if not row or not row["tradable"] or row["volume"] <= 0:
                continue
            assert base.lab.valid(row)
            seq = history[code]
            if seq and abs(seq[-1]["close"] - row["preclose"]) > .011:
                ratio = row["preclose"] / seq[-1]["close"]
                for item in seq:
                    for key in ("low", "close", "tr"):
                        item[key] *= ratio
            previous_low = seq[-1]["low"] if seq else None
            prior_activity_max = max((x["activity"] for x in seq[-5:]), default=0.)
            tr = max(row["high"] - row["low"], abs(row["high"] - row["preclose"]), abs(row["low"] - row["preclose"]))
            activity = row["close"] * row["volume"]
            seq.append(dict(low=row["low"], close=row["close"], tr=tr, activity=activity))
            seq[:] = seq[-14:]
            if (day, code) in original:
                assert len(seq) == 14 and previous_low is not None and prior_activity_max > 0
                out[day, code] = (*original[day, code], previous_low, sum(x["tr"] for x in seq) / 14, prior_activity_max)
    return out


def install_profit_exits(base, install_previous):
    install_previous(base)
    old_signal = base.close_signal

    def close_signal(p, row, feature, profile, day):
        if profile not in NEW:
            old_signal(p, row, feature[:3], profile, day)
            return
        if p["pending"]:
            return

        def sell(reason):
            p["pending"] = dict(kind="full", reason=reason, day=day)

        p["ma17"] = feature[0]
        if feature[1]:
            sell("ma17_two_closes")
            return
        if profile == "ma17_only":
            return
        close = Decimal(str(row["close"]))
        basis = Decimal(str(p["risk_basis"]))
        gain = close / basis - 1
        band = Decimal(str(base.lab.rate(p["code"])))
        peak = max(Decimal(str(p.get("profit_peak_gain", 0))), gain)
        p["profit_peak_gain"] = float(peak)
        activation = band / 2 if profile == "halfband_giveback" else band
        if peak < activation:
            return
        if "profit_arm_day" not in p:
            p["profit_arm_day"] = day
        if profile == "band_unsealed":
            if row["close"] < base.lab.limit_price(row["preclose"], p["code"]):
                sell("band_unsealed_profit")
        elif profile == "halfband_giveback":
            if gain <= peak / 2:
                sell("halfband_half_gain_retrace")
        elif profile in ("band_step", "band_atr"):
            if profile == "band_step":
                floor = max(band / 2, (int(peak / band) - 1) * band)
            else:
                floor = max(band / 2, peak - Decimal(str(feature[4])) * 2 / basis)
            floor = max(floor, Decimal(str(p.get("profit_floor_gain", 0))))
            p["profit_floor_gain"] = float(floor)
            p["profit_floor_below"] = p.get("profit_floor_below", 0) + 1 if gain < floor else 0
            if p["profit_floor_below"] >= 2:
                sell(profile + "_two_closes")
        elif profile == "band_structure":
            watch = p.pop("profit_structure_watch", None)
            if watch is not None and gain < Decimal(str(watch["low_gain"])):
                sell("band_structure_two_lows")
                return
            if row["close"] < feature[3]:
                p["profit_structure_watch"] = dict(day=day, low_gain=float(Decimal(str(row["low"])) / basis - 1))
        elif profile == "band_distribution":
            if (row["close"] < row["open"] and row["close"] < feature[3]
                    and row["close"] * row["volume"] > feature[5]):
                sell("band_high_activity_break_low")
        else:
            raise ValueError(profile)

    base.close_signal = close_signal


def group_metrics(tickets, profiles, base):
    summary = {}
    for profile in profiles:
        positions = [t["positions"][profile] for t in tickets]
        closed = [p for p in positions if not p["remaining"]]
        changes = [p["net_pnl"] - t["positions"]["full30"]["net_pnl"] for p, t in zip(positions, tickets)]
        per_code = defaultdict(float)
        per_week = defaultdict(float)
        for ticket, change in zip(tickets, changes):
            per_code[ticket["code"]] += change
            date = dt.date.fromisoformat(ticket["target_session"])
            per_week[(date - dt.timedelta(days=date.weekday())).isoformat()] += change
        n = len(positions)
        pnl = sum(p["net_pnl"] for p in positions)
        delta = sum(changes)
        without_best_stock = (delta - max(per_code.values())) if per_code else None
        summary[profile] = dict(count=n, closed=len(closed), wins=sum(p["net_pnl"] > 0 for p in closed),
            marked_positive=sum(p["net_pnl"] > 0 for p in positions), open_losses=sum(p["remaining"] > 0 and p["net_pnl"] < 0 for p in positions),
            return_pct=pnl/(50000*n)*100 if n else None, pnl=base._money(pnl), improvement=base._money(delta),
            improved=sum(x > .005 for x in changes), worsened=sum(x < -.005 for x in changes), unchanged=sum(abs(x) <= .005 for x in changes),
            weeks_improved=sum(x > .005 for x in per_week.values()), weeks_worsened=sum(x < -.005 for x in per_week.values()), weeks=len(per_week),
            best_stock_contribution=base._money(max(per_code.values())) if per_code else None,
            improvement_without_best_stock=base._money(without_best_stock) if without_best_stock is not None else None)
    return summary


def uniform_horizon(label, context, base, prior, rows, recs, risks, dividends, **_):
    dates = sorted(rows)
    index = {day: i for i, day in enumerate(dates)}
    cutoff = context.SPEC["windows"][label][1]
    features = context.close_features(rows, {r["code"] for r in recs}, base)
    cohorts = defaultdict(list)
    excluded = []
    for rec in recs:
        target = rec["target_session"]
        if target not in index:
            excluded.append(dict(id=rec["id"], reason="missing target session"))
            continue
        end_i = index[target] + 19
        if end_i >= len(dates) or dates[end_i] > cutoff:
            excluded.append(dict(id=rec["id"], reason="fewer than 20 observed market sessions"))
            continue
        end = dates[end_i]
        cohort = "prior" if label == "proxy" and target < context.SPEC["windows"]["proxy"][0] else "main"
        results = {profile: base.safe(rows, [rec], features, risks, dividends, (target, end), "fixed50", profile,
                                     ticket=True, prior=prior) for profile in context.PROFILES}
        if any("stats" not in result or not result["positions"] for result in results.values()):
            excluded.append(dict(id=rec["id"], reason={k: v.get("reason", v.get("skipped")) for k,v in results.items()}))
            continue
        buys = [next(e for e in r["events"] if e["action"] == "buy") for r in results.values()]
        assert all(buy == buys[0] for buy in buys)
        ticket = dict(id=rec["id"], code=rec["code"], name=rec["name"], target_session=target, horizon_end=end,
                      positions={k: v["positions"][0] for k,v in results.items()})
        cohorts[cohort].append(ticket)
        if label == "formal" and rec.get("explicit_publication"):
            cohorts["actual_publication"].append(ticket)
    return dict(tickets=cohorts, excluded=excluded, metrics={k: group_metrics(v,context.PROFILES,base) for k,v in cohorts.items()})


def configure():
    ctx = load_context()
    old_features = ctx.close_features
    old_install = ctx.install_exit
    old_run = ctx.run_dataset
    ctx.close_features = lambda rows, codes, base: extended_features(rows, codes, base, old_features)
    ctx.install_exit = lambda base: install_profit_exits(base, old_install)

    def run_dataset(label, base, prior, rows, recs, risks, dividends, market, sources):
        result = old_run(label, base, prior, rows, recs, risks, dividends, market, sources)
        result["uniform20"] = uniform_horizon(label, ctx, base, prior, rows, recs, risks, dividends)
        for name, cohort in result["matched"].items():
            tickets = [dict(code=t["code"], target_session=t["results"]["full30"]["entry_date"], positions=t["results"]) for t in cohort["tickets"]]
            cohort["concentration"] = group_metrics(tickets, ctx.PROFILES, base)
        return result

    ctx.run_dataset = run_dataset
    return ctx


def main():
    ctx = configure()
    ctx.main(ROOT, SPEC_PATH)
    results = json.loads((ROOT / "results.json").read_text())
    summary = json.loads((ROOT / "summary.json").read_text())
    for label in ("proxy", "formal"):
        summary[label]["uniform20"] = results[label]["uniform20"]["metrics"]
        summary[label]["uniform20_exclusions"] = len(results[label]["uniform20"]["excluded"])
        summary[label]["concentration"] = {k: v["concentration"] for k,v in results[label]["matched"].items()}
    (ROOT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
