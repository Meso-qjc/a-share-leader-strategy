"""Describe the attainable completed-close gains before the common MA17 exit."""
import json
from decimal import Decimal

import replay


def describe(rows, cohort, cutoff, base):
    dates = sorted(rows)
    paths = []
    for ticket in cohort["tickets"]:
        p = ticket["results"]["ma17_only"]
        code = p["code"]
        basis = Decimal(str(p["entry_price"]))
        last_close = None
        peaks = []
        for day in dates:
            if day < p["entry_date"] or day > cutoff:
                continue
            if p["exit_date"] and day >= p["exit_date"]:
                break
            row = rows[day][code]
            if last_close is not None and abs(last_close - row["preclose"]) > .011:
                basis *= Decimal(str(row["preclose"])) / Decimal(str(last_close))
            last_close = row["close"]
            if row["tradable"] and row["volume"] > 0:
                peaks.append(float(Decimal(str(last_close)) / basis - 1))
        assert peaks
        paths.append(dict(id=ticket["id"], max_close_gain=max(peaks), min_close_gain=min(peaks),
                          ma17_net_return_pct=p["return_pct"], band=base.lab.rate(code), open=bool(p["remaining"])))
    losses = [p for p in paths if p["ma17_net_return_pct"] < 0]
    groups = {"all": paths, "ma17_losing": losses}
    return dict(paths=paths, counts={k:dict(n=len(v),
        positive=sum(p["max_close_gain"] > 0 for p in v),
        half_band=sum(p["max_close_gain"] >= p["band"] / 2 for p in v),
        one_band=sum(p["max_close_gain"] >= p["band"] for p in v),
        two_band=sum(p["max_close_gain"] >= 2 * p["band"] for p in v),
        above30=sum(p["max_close_gain"] > .30 for p in v)) for k,v in groups.items()})


def main():
    ctx = replay.load_context()
    base = ctx.load_base()
    prior = base.previous_module()
    results = json.loads((replay.ROOT / "results.json").read_text())
    grid, study = prior.load_grid()
    prior.load_grid = lambda: (grid, study)
    rows, _, _, _, _ = base.proxy_inputs(prior, "2026-07-14", "2026-11-06")
    output = {w: describe(rows, v, ctx.SPEC["windows"][w][1], base) for w,v in results["proxy"]["matched"].items()}
    del rows, study
    prior.END = replay.SPEC["cutoff"]
    rows, _, _, _, _ = base.formal_inputs(prior)
    output["formal"] = describe(rows, results["formal"]["matched"]["formal"], replay.SPEC["cutoff"], base)
    (replay.ROOT / "reach-diagnostics.json").write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v["counts"] for k,v in output.items()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
