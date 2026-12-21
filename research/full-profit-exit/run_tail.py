"""One first reduction and one final sale, using fixed research hypotheses."""
from decimal import Decimal
import json

import replay

ROOT = replay.ROOT
SPEC_PATH = ROOT / "tail-spec.json"
SPEC = json.loads(SPEC_PATH.read_text())


def install_tail(base, install_previous):
    install_previous(base)
    previous = base.close_signal

    def close_signal(p, row, feature, profile, day):
        if not profile.startswith("partial25_"):
            previous(p, row, feature, profile, day)
            return
        if p["pending"] and p["pending"]["kind"] == "full":
            return

        def sell(reason):
            p["pending"] = dict(kind="full", reason=reason, day=day)

        p["ma17"] = feature[0]
        if feature[1]:
            sell("ma17_two_closes")
            return
        gain = Decimal(str(row["close"])) / Decimal(str(p["risk_basis"])) - 1
        band = Decimal(str(base.lab.rate(p["code"])))
        if profile == "partial25_twoband" and gain >= 2 * band:
            sell("tail_twoband_profit")
            return
        if not p["partial_done"]:
            if p["pending"] or gain < band:
                return
            qty = p["initial_quantity"] // 4
            if not p["code"].startswith("688"):
                qty = qty // 100 * 100
            minimum = 200 if p["code"].startswith("688") else 100
            if minimum <= qty < p["remaining"]:
                p["pending"] = dict(kind="partial", reason="first_band_quarter", day=day, quantity=qty)
                return
            p["partial_done"] = True
            p["partial_unavailable"] = True
            p["partial_unavailable_day"] = day
        if profile == "partial25_protect":
            p["tail_below_profit_count"] = p.get("tail_below_profit_count", 0) + 1 if gain < band / 2 else 0
            if p["tail_below_profit_count"] >= 2:
                sell("tail_profit_floor_two_closes")
        elif profile == "partial25_weakness":
            midpoint = (Decimal(str(row["high"])) + Decimal(str(row["low"]))) / 2
            if gain <= band / 2 or (row["close"] < row["preclose"] and Decimal(str(row["close"])) <= midpoint):
                sell("tail_weak_close_or_floor")
        elif profile not in ("partial25_ma17", "partial25_twoband"):
            raise ValueError(profile)

    base.close_signal = close_signal


def main():
    ctx = replay.configure()
    ctx.ARMS = [(s,p) for s in SPEC["sizing_controls"] for p in SPEC["profiles"]]
    ctx.PROFILES = tuple(SPEC["profiles"])
    old_install = ctx.install_exit
    ctx.install_exit = lambda base: install_tail(base, old_install)
    output = ROOT / "tail-study"
    ctx.main(output, SPEC_PATH)
    results = json.loads((output / "results.json").read_text())
    summary = json.loads((output / "summary.json").read_text())
    for label in ("formal", "proxy"):
        data = results[label]
        for run in data["details"].values():
            assert all(len(p["sales"]) <= 2 for p in run.get("positions", []))
        summary[label]["uniform20"] = data["uniform20"]["metrics"]
        summary[label]["uniform20_exclusions"] = len(data["uniform20"]["excluded"])
        summary[label]["concentration"] = {w: v["concentration"] for w,v in data["matched"].items()}
        summary[label]["partial_counts"] = {}
        for arm, run in data["details"].items():
            ps = run.get("positions", [])
            summary[label]["partial_counts"][arm] = dict(actual_first_sales=sum(any(s["reason"] == "first_band_quarter" for s in p["sales"]) for p in ps),
                unavailable=sum(bool(p.get("partial_unavailable")) for p in ps), two_sales=sum(len(p["sales"]) == 2 for p in ps))
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
