"""Evaluate the pre-registered arms on only recommendations after the freeze."""
import argparse
import datetime as dt
import json

import replay


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--as-of", required=True, type=dt.date.fromisoformat)
    args = parser.parse_args()
    plan = json.loads((replay.ROOT / "forward-plan.json").read_text())
    start = plan["first_signal_session"]
    end = args.as_of.isoformat()
    if end < start:
        print(json.dumps({"status": "pending_first_session", "first_signal_session": start}))
        return
    base = replay.load_base()
    prior = base.previous_module()
    replay.install_exit(base)
    prior.END = end
    rows, recs, risks, dividends, sources = base.formal_inputs(prior)
    recs = [r for r in recs if start <= r["signal_date"] and r["target_session"] <= end]
    expected = [day for day in base.lab.market_days(replay.PROJECT, end, sources) if start <= day <= end]
    decision_status = {}
    for day in expected:
        path = replay.RESEARCH / f"{day}-final-decision.json"
        if day not in rows or not path.exists():
            raise ValueError(f"{day}: prospective price or archived decision unavailable")
        decision = json.loads(path.read_text())
        if (decision.get("trade_date") != day or not isinstance(decision.get("conditional_candidates"), list)
                or not decision.get("published_at")):
            raise ValueError(f"{day}: incomplete prospective decision archive")
        decision_status[day] = decision.get("status", "status_disclosed_in_report")
    market = replay.formal_market(recs, sources, base)
    features, factors = replay.prepared(base, rows, recs, market)
    arms = {}
    for sizing, profile in plan["arms"]:
        arms[sizing + "-" + profile] = base.safe(rows, recs, features, risks, dividends,
            (start, end), sizing, profile, prior=prior, exact_time=True, locked=True)
    profiles = tuple(dict.fromkeys(profile for _, profile in plan["arms"]))
    matched, excluded = [], []
    for rec in recs:
        tickets = {profile: base.safe(rows, [rec], features, risks, dividends,
                   (rec["target_session"], end), "fixed50", profile, prior=prior,
                   exact_time=True, locked=True, ticket=True) for profile in profiles}
        if any("stats" not in t or not t["positions"] for t in tickets.values()):
            excluded.append({"id": rec["id"], "reasons": {k: v.get("reason", v.get("skipped")) for k, v in tickets.items()}})
            continue
        fills = [next(e for e in t["events"] if e["action"] == "buy") for t in tickets.values()]
        assert all(fill == fills[0] for fill in fills)
        matched.append({"id": rec["id"], "positions": {k: v["positions"][0] for k, v in tickets.items()}})
    result = dict(as_of=end, first_signal_session=start, status="research_only", decision_status=decision_status,
                  signals=len(recs), missing_factors=[r["id"] for r in recs if r["id"] not in factors],
                  market=market, arms=arms, matched_tickets=matched, ticket_exclusions=excluded)
    path = replay.ROOT / f"forward-{end}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({"as_of": end, "signals": len(recs), "matched": len(matched),
                      "arms": {k: v.get("stats", v) for k, v in arms.items()}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
