"""Study author-inspired break-board exits on archived entries; research only."""
import importlib.util
import json
import os
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SPEC_PATH = ROOT / "spec.json"
SPEC = json.loads(SPEC_PATH.read_text())
PROJECT = Path(os.environ.get("LEADER_RESEARCH_PROJECT", ROOT.parents[3])).expanduser().resolve()
if not (PROJECT / "src/a_share_phase_analyzer").is_dir() and "LEADER_RESEARCH_PROJECT" not in os.environ:
    PROJECT = ROOT.parents[2] / "a-share-phase-analyzer"


def load_profit():
    path = ROOT.parent / "full-profit-exit" / "replay.py"
    if not path.exists():
        path = PROJECT / "output/leader/research/full-profit-exit-2026-12-21/replay.py"
    spec = importlib.util.spec_from_file_location("profit_context", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def entry_routes(candidate):
    gate = candidate.get("article_entry", candidate.get("route"))
    if not isinstance(gate, dict) or gate.get("allowed") is not True or not gate.get("routes"):
        raise ValueError("Archived explicit entry route unavailable")
    ids = sorted({r["id"] for r in gate["routes"]})
    assert ids
    return ids


def attach_routes(base):
    old_proxy = base.proxy_inputs
    old_formal = base.formal_inputs
    old_factor = base.factor_features

    def proxy_inputs(prior, *args, **kwargs):
        data = old_proxy(prior, *args, **kwargs)
        _, study = prior.load_grid()
        by_id = {day["date"] + "-" + c["code"].split(".")[-1]: c for day in study.data["decisions"] for c in day["candidates"]}
        for rec in data[1]:
            rec["entry_routes"] = entry_routes(by_id[rec["id"]])
        return data

    def formal_inputs(prior):
        data = old_formal(prior)
        for rec in data[1]:
            doc = json.loads(Path(rec["source_report"]).read_text())
            candidate = next(c for c in doc["conditional_candidates"] if c.get("quote", c)["code"] == rec["code"])
            rec["entry_routes"] = entry_routes(candidate)
        return data

    def factors(rows, recs):
        data = old_factor(rows, recs)
        for rec in recs:
            if rec["id"] in data:
                data[rec["id"]]["entry_routes"] = rec["entry_routes"]
        return data

    base.proxy_inputs = proxy_inputs
    base.formal_inputs = formal_inputs
    base.factor_features = factors


def install_break(base, install_previous):
    install_previous(base)
    old = base.close_signal

    def close_signal(p, row, feature, profile, day):
        if profile not in ("all_unsealed", "route_unsealed", "route_repair", "route_quarter"):
            old(p, row, feature, profile, day)
            return
        if profile != "all_unsealed" and "current_limit_leader" not in p["factors"]["entry_routes"]:
            old(p, row, feature, "full30", day)
            return
        if p["pending"] and p["pending"]["kind"] == "full":
            return

        def sell(reason):
            p["pending"] = dict(kind="full", reason=reason, day=day)

        p["ma17"] = feature[0]
        if feature[1]:
            sell("ma17_two_closes")
            return
        sealed = row["close"] >= base.lab.limit_price(row["preclose"], p["code"])
        if profile in ("all_unsealed", "route_unsealed"):
            if not sealed:
                sell("first_unsealed_close")
        elif profile == "route_repair":
            watch = p.pop("board_repair_watch", None)
            if sealed:
                p["board_repair_requires_seal"] = False
                return
            basis = Decimal(str(p["risk_basis"]))
            gain = Decimal(str(row["close"])) / basis - 1
            if watch:
                if watch["down"] and row["close"] > row["preclose"] and gain >= Decimal(str(watch["pre_break_gain"])):
                    p["board_repair_requires_seal"] = True
                else:
                    sell("no_reseal_or_recovery")
            elif p.get("board_repair_requires_seal"):
                sell("recovery_not_followed_by_seal")
            else:
                p["board_repair_watch"] = dict(day=day, down=row["close"] < row["preclose"],
                    pre_break_gain=float(Decimal(str(row["preclose"])) / basis - 1))
        elif profile == "route_quarter" and not sealed:
            if p["partial_done"] or p["pending"]:
                sell("unsealed_tail_or_blocked_reduction")
                return
            qty = p["initial_quantity"] // 4
            if not p["code"].startswith("688"):
                qty = qty // 100 * 100
            minimum = 200 if p["code"].startswith("688") else 100
            if minimum <= qty < p["remaining"]:
                p["pending"] = dict(kind="partial", reason="first_unsealed_quarter", day=day, quantity=qty)
            else:
                p["break_partial_unavailable"] = True
                sell("unsealed_partial_lot_unavailable")

    base.close_signal = close_signal


def configure():
    profit = load_profit()
    ctx = profit.configure()
    ctx.ARMS = [(s,p) for s in SPEC["sizing_controls"] for p in SPEC["profiles"]]
    ctx.PROFILES = tuple(SPEC["profiles"])
    previous_load = ctx.load_base
    previous_install = ctx.install_exit

    def load():
        base = previous_load()
        attach_routes(base)
        return base

    ctx.load_base = load
    ctx.install_exit = lambda base: install_break(base, previous_install)
    return ctx


def main():
    ctx = configure()
    ctx.main(ROOT, SPEC_PATH)
    data = json.loads((ROOT / "results.json").read_text())
    summary = json.loads((ROOT / "summary.json").read_text())
    for label in ("formal", "proxy"):
        d = data[label]
        summary[label]["board_candidates"] = sum("current_limit_leader" in f["entry_routes"] for f in d["factors"].values())
        summary[label]["uniform20"] = d["uniform20"]["metrics"]
        summary[label]["concentration"] = {w: v["concentration"] for w,v in d["matched"].items()}
        for run in d["details"].values():
            assert all(len(p["sales"]) <= 2 for p in run.get("positions", []))
    (ROOT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
