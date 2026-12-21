"""Run this round's separate pre-registered comparison on later dated decisions."""
import argparse
import datetime as dt
import json

import replay
from run_tail import install_tail


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--as-of", required=True, type=dt.date.fromisoformat)
    end = parser.parse_args().as_of.isoformat()
    plan = json.loads((replay.ROOT / "forward-plan.json").read_text())
    start = plan["first_signal_session"]
    if end < start:
        print(json.dumps({"status": "pending_first_session", "first_signal_session": start}))
        return
    ctx = replay.configure()
    base = ctx.load_base()
    install_tail(base, ctx.install_exit)
    prior = base.previous_module()
    prior.END = end
    rows, recs, risks, dividends, sources = base.formal_inputs(prior)
    expected = [d for d in base.lab.market_days(replay.PROJECT, end, sources) if start <= d <= end]
    decisions = {}
    for day in expected:
        path = ctx.RESEARCH / f"{day}-final-decision.json"
        if day not in rows or not path.exists():
            raise ValueError(f"{day}: incomplete prospective session")
        doc = json.loads(path.read_text())
        if doc.get("trade_date") != day or not doc.get("published_at") or not isinstance(doc.get("conditional_candidates"), list):
            raise ValueError(f"{day}: invalid prospective decision archive")
        decisions[day] = doc.get("status", "disclosed_in_report")
    recs = [r for r in recs if start <= r["signal_date"] and r["target_session"] <= end]
    market = ctx.formal_market(recs, sources, base)
    features, factors = ctx.prepared(base, rows, recs, market)
    arms = {}
    for sizing in plan["sizing_controls"]:
        for profile in plan["profiles"]:
            arms[sizing + "-" + profile] = base.safe(rows, recs, features, risks, dividends, (start,end), sizing, profile,
                prior=prior, exact_time=True, locked=True)
    tickets, excluded = [], []
    for rec in recs:
        runs = {p: base.safe(rows,[rec],features,risks,dividends,(rec["target_session"],end),"fixed50",p,
                    prior=prior,exact_time=True,locked=True,ticket=True) for p in plan["profiles"]}
        if any("stats" not in r or not r["positions"] for r in runs.values()):
            excluded.append(dict(id=rec["id"], reasons={k:v.get("reason",v.get("skipped")) for k,v in runs.items()}))
            continue
        fills = [next(e for e in r["events"] if e["action"]=="buy") for r in runs.values()]
        assert all(e==fills[0] for e in fills)
        tickets.append(dict(id=rec["id"], code=rec["code"], target_session=rec["target_session"],
                            positions={p:r["positions"][0] for p,r in runs.items()}))
    metrics = replay.group_metrics(tickets, plan["profiles"], base)
    summary = dict(as_of=end, status="prospective_research", decisions=decisions, signals=len(recs),
                   missing_factors=[r["id"] for r in recs if r["id"] not in factors], matched=metrics,
                   arms={k:r.get("stats",r) for k,r in arms.items()})
    output = replay.ROOT / f"forward-{end}.json"
    output.write_text(json.dumps(summary | dict(full_arms=arms, tickets=tickets, exclusions=excluded),ensure_ascii=False,indent=2)+"\n")
    print(json.dumps(summary,ensure_ascii=False))


if __name__ == "__main__":
    main()
