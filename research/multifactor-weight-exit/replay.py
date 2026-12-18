"""Local-only, pre-specified comparison of portfolio sizing and +30% exits."""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import importlib.util
import json
import math
import os
from collections import Counter, defaultdict
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from a_share_phase_analyzer import leader_lab as lab, leader_paper as paper
from a_share_phase_analyzer.leader_backtest import (
    IncompleteReplayInput, ReplayCosts, ReplayPrice, _fees, _fill_price, _money,
    is_sh_sz_a_share,
)
from a_share_phase_analyzer.leader_hold30 import reaches_hold30

ROOT = Path(__file__).resolve().parent
PROJECT = Path(os.environ.get("LEADER_RESEARCH_PROJECT", ROOT.parents[2] / "a-share-phase-analyzer")).expanduser().resolve()
RESEARCH = PROJECT / "output/leader/research"
SPEC = json.loads((ROOT / "spec.json").read_text())
END = SPEC["cutoff"]
ARMS = [tuple(arm) for arm in SPEC["arms"]]
PROFILES = tuple(dict.fromkeys(profile for _, profile in ARMS))
COSTS = ReplayCosts()


def previous_module():
    path = RESEARCH / "hold30-no-stop-2026-12-17/replay.py"
    spec = importlib.util.spec_from_file_location("prior_hold30", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.END == END
    return module


def heat(up_ratio, count, strong_peers):
    assert 0 <= up_ratio <= 1 and count > 1 and 0 <= strong_peers < count
    breadth = max(0., min(1., (up_ratio - .5) / .5))
    strength = min(1., strong_peers / (count - 1) / .30)
    score = (breadth + strength) / 2
    return dict(up_ratio=up_ratio, members=count, strong_peers=strong_peers,
                heat=score, weight=.10 + .40 * score)


def formal_heat(rec, rows, sources):
    day, code = rec["signal_date"], rec["code"]
    file = Path(rec["source_report"])
    report = json.loads(file.read_text())
    c = next(c for c in report["conditional_candidates"] if c.get("quote", c)["code"] == code)
    pool = c["industry"]
    # Final dated pool audit takes precedence; otherwise use the referenced or
    # canonical contemporaneous full-concept analysis. No current membership.
    paths = [RESEARCH / f"{day}-pool-audit.json"]
    if report.get("source_analysis"):
        paths.append(RESEARCH / Path(report["source_analysis"]).name)
    paths.extend(RESEARCH / Path(p).name for p in report.get("inputs_sha256", {})
                 if "strict-concepts-verified" in p)
    paths.append(RESEARCH / f"{day}-strict-concepts-verified-close.json")
    for path in dict.fromkeys(paths):
        if not path.exists():
            continue
        data = json.loads(path.read_text())
        if data.get("trade_date", data.get("date")) != day:
            continue
        entries = data.get("pools", data.get("sectors", []))
        if not isinstance(entries, list):
            continue
        item = next((v for v in entries if v.get("name") == pool), None)
        if not item or item.get("membership_complete") is False or item.get("missing_quotes") or item.get("absent_dated_close_codes"):
            continue
        support = item.get("support")
        if support:
            n = support["member_valid"]
            if support["member_total"] != n or item.get("eligible_members") != n:
                continue
            up = support["up_ratio"]
            strong = support["strong_count"]
            own = code in support["strong_codes"]
            # Earliest archive predates explicit membership_complete flag.
            # Its contemporaneous member file must contain every listed member.
            if item.get("membership_complete") is not True:
                member_path = RESEARCH / f"{day}-concept-members-verified.json"
                members = json.loads(member_path.read_text())["sectors"][pool]
                if len(set(members["codes"])) != members["source_member_count"] or code not in members["codes"]:
                    continue
                sources.add(member_path)
        else:
            n = item.get("valid", item.get("valid_members"))
            up_count = item.get("up", item.get("up_count"))
            strong = item.get("strong_count", item.get("strong"))
            if any(v is None for v in (n, up_count, strong)) or not n:
                continue
            if item.get("membership_complete") is not True and not item.get("support_pass"):
                continue
            up = up_count / n
            strong_codes = item.get("strong_codes")
            if strong_codes is None and isinstance(item.get("strong_members"), list):
                strong_codes = [a["code"] if isinstance(a, dict) else a for a in item["strong_members"]]
            own = code in strong_codes if strong_codes is not None and len(strong_codes) == strong else c["quote"]["pct"] >= (6 if lab.rate(code) == .2 else 3)
        if n <= 1 or strong < int(own) or up < .5:
            continue
        sources.add(path)
        return heat(up, n, strong - int(own)) | {"pool": pool, "source": str(path.relative_to(PROJECT))}
    return None


def proxy_inputs(prior, signal_start="2026-08-07", signal_end="2026-11-06"):
    grid, study = prior.load_grid()
    dividends = prior.verified_rights(study)
    candidates = []
    for d in study.data["decisions"]:
        day = d["date"]
        if not signal_start <= day < signal_end:
            continue
        next_day = study.days[study.days.index(day) + 1]
        for rank, full_code in enumerate(d["ranked_codes"][:2], 1):
            c = next(c for c in d["candidates"] if c["code"] == full_code)
            s = c["support"]
            code = full_code.split(".")[-1]
            assert s["member_valid"] == s["member_total"] and s["passes"]
            h = heat(s["up_ratio"], s["member_valid"], s["strong_count"] - int(code in s["strong_codes"]))
            candidates.append(dict(id=day+"-"+code, code=code, name=c["name"], rank=rank,
                                   signal_date=day, target_session=next_day, publication_too_late=False,
                                   heat=h | {"pool": c["industry"], "source": "frozen industry proxy"}))
    rows = trim(study.rows, {c["code"] for c in candidates})
    sources = {grid.SOURCE/"prepared.json.gz", grid.ROOT/"spec-frozen.json", prior.ROOT/"rights.json"}
    return rows, candidates, [], dividends, sources


def formal_inputs(prior):
    rows, candidates, risks, _, sources, repairs = prior.source_rows()
    for c in candidates:
        document = json.loads(Path(c["source_report"]).read_text())
        c["explicit_publication"] = document.get("published_at")
        c["heat"] = formal_heat(c, rows, sources)
    return trim(rows, {c["code"] for c in candidates}), candidates, risks, {}, sources


def trim(rows, codes):
    return {day: {c: r for c, r in daily.items() if c in codes} for day, daily in rows.items()}


def ma_features(rows, codes):
    history = defaultdict(list)
    previous = defaultdict(bool)
    out = {}
    for day, daily in sorted(rows.items()):
        for code in codes:
            r = daily.get(code)
            if not r or not r["tradable"] or r["volume"] <= 0:
                continue
            assert lab.valid(r), (day, code)
            seq = history[code]
            if seq and abs(seq[-1]-r["preclose"]) > .011:
                ratio = r["preclose"] / seq[-1]
                seq[:] = [v * ratio for v in seq]
            seq.append(r["close"])
            if len(seq) >= 41:
                ma = sum(seq[-17:]) / 17
                below = seq[-1] < ma
                out[day, code] = (ma, below and previous[code])
                previous[code] = below
    return out


def factor_features(rows, recs):
    """Compute factors only from completed bars through the signal session."""
    signals = {(r["signal_date"], r["code"]): r for r in recs}
    history = defaultdict(list)
    result = {}
    codes = {r["code"] for r in recs}
    for day, daily in sorted(rows.items()):
        for code in codes:
            row = daily.get(code)
            if not row or not row["tradable"] or row["volume"] <= 0:
                continue
            assert lab.valid(row), (day, code)
            seq = history[code]
            if seq and abs(seq[-1]["close"] - row["preclose"]) > .011:
                adjustment = row["preclose"] / seq[-1]["close"]
                for bar in seq:
                    bar["close"] *= adjustment
                    bar["tr"] *= adjustment
            close = row["close"]
            tr = max(row["high"]-row["low"], abs(row["high"]-row["preclose"]),
                     abs(row["low"]-row["preclose"]))
            seq.append(dict(close=close,tr=tr,activity=close*row["volume"]))
            seq[:] = seq[-41:]
            rec = signals.get((day,code))
            if rec is None or rec["heat"] is None or len(seq)<41:
                continue
            closes = [bar["close"] for bar in seq[-21:]]
            path = sum(abs(b-a) for a,b in zip(closes,closes[1:]))
            efficiency = min(1., max(0., (closes[-1]-closes[0])/path)) if path else 0.
            activity_ratio = (sum(x["activity"] for x in seq[-5:])/5) / (
                sum(x["activity"] for x in seq[-25:-5])/20)
            activity = min(1., max(0., activity_ratio/2))
            atr14 = sum(x["tr"] for x in seq[-14:])/14
            ma17 = sum(x["close"] for x in seq[-17:])/17
            atr_r = 2*atr14/close
            if not 0 < atr_r < 1:
                continue
            distance = max(0.,(close-ma17)/close)
            risk_distance = max(atr_r,distance)
            risk_weight = min(.5,max(.1,.02/risk_distance))
            h=rec["heat"]["heat"]
            activity_weight=.1+.4*(h+efficiency+activity)/3
            weights={"heat":rec["heat"]["weight"],"trend":.1+.4*(h+efficiency)/2,
                     "activity":activity_weight,"risk":risk_weight,
                     "combined":min(activity_weight,risk_weight)}
            assert all(.1-1e-9 <= w <= .5+1e-9 for w in weights.values())
            result[rec["id"]]=dict(date=day,efficiency=efficiency,activity_ratio=activity_ratio,
                activity_score=activity,atr14=atr14,atr_r=atr_r,ma17=ma17,
                distance_to_ma17=distance,risk_distance=risk_distance,weights=weights)
    return result


def row_for(rows, day, code):
    row = rows[day].get(code)
    if not row or not math.isfinite(row["close"]) or row["close"] <= 0:
        raise IncompleteReplayInput(f"{day} {code}: missing valuation")
    return row


def opening(row, code, costs, sell=False):
    assert is_sh_sz_a_share(paper.security(code))
    if not row["tradable"] or row["volume"] <= 0:
        return None
    if row["st"]:
        if sell:
            raise IncompleteReplayInput(f"{code}: special-state exact limits needed")
        return None
    if not lab.valid(row):
        raise IncompleteReplayInput(f"{code}: malformed OHLCV")
    return _fill_price(ReplayPrice(paper.security(code), row["open"], row["close"], True,
                                  lab.limit_price(row["preclose"], code), lab.limit_price(row["preclose"], code,-1)),
                       sell=sell, costs=costs)


def close_signal(p, row, feature, profile, day):
    if p["pending"] and p["pending"]["kind"] == "full":
        return
    ma, twice = feature
    p["ma17"] = ma
    if twice:
        p["pending"] = dict(kind="full", reason="ma17_two_closes", day=day)
        return
    close = row["close"]
    if profile.startswith("atrstop"):
        basis = Decimal(str(p["risk_basis"]))
        risk = Decimal(str(p["factors"]["atr_r"]))
        if Decimal(str(close)) <= basis*(1-risk):
            p["pending"] = dict(kind="full", reason="atr_initial_stop", day=day)
            return
        if profile == "atrstop2r":
            if Decimal(str(close)) >= basis*(1+2*risk):
                p["pending"] = dict(kind="full", reason="two_r_profit", day=day)
            return
        profile = "half30" if profile == "atrstophalf30" else "full30"
    if reaches_hold30(close, p["entry_price"]):
        p["armed"] = True
    if not p["armed"]:
        return
    p["peak"] = max(close, p["peak"])
    if profile == "full30":
        p["pending"] = dict(kind="full", reason="profit30", day=day)
    elif profile == "limit30":
        if close < lab.limit_price(row["preclose"], p["code"]):
            p["pending"] = dict(kind="full", reason="profit30_limit_opened", day=day)
    elif profile == "half30":
        if not p["partial_done"] and not p["pending"]:
            desired = p["initial_quantity"] // 2
            if not p["code"].startswith("688"):
                desired = desired // 100 * 100
            if desired >= (200 if p["code"].startswith("688") else 100):
                p["pending"] = dict(kind="partial", reason="profit30_half", day=day, quantity=desired)
            else:
                p["partial_done"] = True
                p["partial_unavailable"] = True
    elif profile == "trail30":
        if Decimal(str(close)) <= Decimal(str(p["peak"])) * Decimal(".90"):
            p["pending"] = dict(kind="full", reason="profit30_trailing10", day=day)
    else:
        raise ValueError(profile)


def simulate(rows, recs, features, risks, dividends, window, sizing, profile,
             *, costs=COSTS, locked=False, exact_time=False, ticket=False, prior=None):
    dates = [d for d in sorted(rows) if window[0] <= d <= window[1]]
    assert dates and dates[-1] == window[1]
    start_cash = 50000. if ticket else float(SPEC["capital"])
    cash = start_cash
    equity = start_cash
    holdings, positions, events, curve, skipped = {}, [], [], [], []
    by_day = defaultdict(list)
    risks_by_day = defaultdict(list)
    for rec in recs:
        by_day[rec["target_session"]].append(rec)
    for event in risks:
        risks_by_day[event["execution_day"]].append(event)

    def adverse(day, code):
        return any(not e.get("codes") or code in e["codes"] for e in risks_by_day[day])

    for day in dates:
        held_at_open = set(holdings)
        slots_at_open = len(holdings)
        budget_cash = cash if ticket else max(0., _money(cash - equity * SPEC["cash_reserve_fraction"]))
        for code in sorted(held_at_open):
            p = holdings[code]
            row = row_for(rows, day, code)
            if abs(p["last_close"] - row["preclose"]) > .011:
                if (day, code) not in dividends:
                    raise IncompleteReplayInput(f"{day} {code}: unverified cash/share action")
                amount = dividends[day, code]
                credit = _money(p["remaining"] * amount)
                cash = _money(cash + credit)
                p["proceeds"] = _money(p["proceeds"] + credit)
                p["cash_dividend_per_share"] += amount
                p["risk_basis"] *= row["preclose"] / p["last_close"]
                events.append(dict(date=day, code=code, id=p["id"], action="dividend", credit=credit, quantity=p["remaining"]))
            if adverse(day, code) or row["st"]:
                p["pending"] = dict(kind="full", reason="confirmed_risk", day=day)
            pending = p["pending"]
            if not pending:
                continue
            assert day > p["entry_date"]
            qty = p["remaining"] if pending["kind"] == "full" else pending["quantity"]
            fill = opening(row, code, costs, sell=True)
            if fill is None:
                events.append(dict(date=day, code=code, id=p["id"], action="sell_blocked", reason=pending["reason"]))
                continue
            gross = _money(qty * fill)
            fee = _fees(gross, True, costs)
            if p["cash_dividend_per_share"]:
                fee = _money(fee + prior.dividend_tax(p, qty, day))
            net = _money(gross - fee)
            cash = _money(cash + net)
            p["proceeds"] = _money(p["proceeds"] + net)
            p["remaining"] -= qty
            sale = dict(date=day, code=code, id=p["id"], action="sell", quantity=qty, price=fill,
                        fees=fee, reason=pending["reason"], signal_date=pending["day"], net=net)
            events.append(sale)
            p["sales"].append(sale)
            p["pending"] = None
            if p["remaining"] == 0:
                p["exit_date"] = day
                del holdings[code]
            else:
                p["partial_done"] = True
        for rec in sorted(by_day[day], key=lambda r: r["rank"]):
            code = rec["code"]
            def skip(reason):
                skipped.append(dict(date=day, id=rec["id"], code=code, reason=reason))
            if rec.get("publication_too_late") or (exact_time and not rec.get("explicit_publication")):
                skip("publication"); continue
            if rec["heat"] is None or rec.get("factors") is None:
                skip("factor_unavailable"); continue
            if adverse(day, code):
                skip("known_risk"); continue
            if code in held_at_open or code in holdings:
                skip("duplicate"); continue
            if slots_at_open >= (1 if ticket else SPEC["max_positions"]):
                skip("no_slot"); continue
            weight = rec["factors"]["weights"].get(sizing)
            if weight is None:
                weight = SPEC["sizing"][sizing]
            budget = _money(min(budget_cash, equity * weight)) if not ticket else budget_cash
            if budget < equity * .10 - .005 and not ticket:
                skip("reserve"); continue
            row = row_for(rows, day, code)
            fill = opening(row, code, costs)
            if fill is None:
                skip("opening_blocked"); continue
            if (day, code) not in features:
                raise IncompleteReplayInput(f"{day} {code}: daily history unavailable")
            quantity_price = fill
            if locked:
                signal = row_for(rows, rec["signal_date"], code)
                quantity_price = lab.limit_price(signal["close"], code)
                if fill > quantity_price:
                    skip("locked_price_exceeded"); continue
            qty = lab.shares(budget, quantity_price, code, costs)
            if not qty:
                skip("lot"); continue
            gross = _money(qty*fill)
            fee = _fees(gross, False, costs)
            outlay = _money(gross+fee)
            assert outlay <= budget + .005 and outlay <= cash + .005
            if not ticket:
                assert outlay <= .5 * equity + .005 and budget_cash - outlay >= -.005
            cash = _money(cash-outlay)
            budget_cash = _money(budget_cash-outlay)
            slots_at_open += 1
            p = dict(id=rec["id"], code=code, name=rec["name"], signal_date=rec["signal_date"],
                     entry_date=day, entry_price=fill, initial_quantity=qty, remaining=qty,
                     outlay=outlay, proceeds=0., last_close=row["close"], pending=None,
                     armed=False, peak=0., partial_done=False, sales=[], exit_date=None,
                     cash_dividend_per_share=0., heat=rec["heat"], factors=rec["factors"],
                     risk_basis=fill, target_weight=weight,
                     actual_weight=outlay/equity)
            positions.append(p); holdings[code] = p
            events.append(dict(date=day, code=code, id=p["id"], action="buy", quantity=qty, price=fill,
                               fees=fee, outlay=outlay, weight=weight, actual_weight=outlay/equity,
                               budget=budget, signal_date=rec["signal_date"]))
        marks = 0.
        for code,p in holdings.items():
            row = row_for(rows,day,code)
            if row["tradable"] and row["volume"] > 0:
                if (day, code) not in features:
                    raise IncompleteReplayInput(f"{day} {code}: MA17 unavailable")
                close_signal(p, row, features[day, code], profile, day)
            p["last_close"] = row["close"]
            marks += _money(p["remaining"]*row["close"])
        equity = _money(cash+marks)
        assert cash >= 0 and len(holdings) <= SPEC["max_positions"]
        curve.append(dict(date=day, cash=cash, market_value=_money(marks), equity=equity, held=len(holdings)))
    for p in positions:
        value = _money(p["remaining"] * p["last_close"])
        p["net_pnl"] = _money(p["proceeds"]+value-p["outlay"])
        p["return_pct"] = p["net_pnl"]/p["outlay"]*100
    closed = [p for p in positions if p["remaining"] == 0]
    wins = sum(p["net_pnl"] > 0 for p in closed)
    positives = sum(p["net_pnl"] > 0 for p in positions)
    peak = start_cash
    dd = 0.
    for bar in curve:
        peak = max(peak,bar["equity"])
        dd = min(dd, (bar["equity"]/peak-1)*100)
    stats = dict(return_pct=(equity/start_cash-1)*100, assets=equity, drawdown_pct=dd,
                 filled=len(positions), closed=len(closed), wins=wins,
                 win_pct=100*wins/len(closed) if closed else None, open=len(positions)-len(closed),
                 marked_positive=positives, marked_positive_pct=100*positives/len(positions) if positions else None,
                 avg_exposure=100*sum(x["market_value"]/x["equity"] for x in curve)/len(curve),
                 fees=_money(sum(e.get("fees",0) for e in events)), skip=dict(Counter(s["reason"] for s in skipped)),
                 exit_reasons=dict(Counter(p["sales"][-1]["reason"] for p in closed)),
                 avg_entry_weight=100*sum(p["actual_weight"] for p in positions)/len(positions) if positions else None)
    verify_book(rows, curve, events, start_cash, positions)
    return dict(stats=stats, curve=curve, events=events, positions=positions, skipped=skipped)


def verify_book(rows, curve, events, start, positions):
    cash = start
    shares = {}
    by_date = defaultdict(list)
    for e in events:
        by_date[e["date"]].append(e)
    for bar in curve:
        day = bar["date"]
        for e in by_date[day]:
            code, qty = e["code"], e.get("quantity")
            if e["action"] == "buy":
                assert code not in shares
                shares[code] = qty
                cash = _money(cash-e["outlay"])
            elif e["action"] == "sell":
                assert shares[code] >= qty
                shares[code] -= qty
                if not shares[code]:
                    del shares[code]
                cash = _money(cash+e["net"])
            elif e["action"] == "dividend":
                assert shares[code] == qty
                cash = _money(cash+e["credit"])
        mark = sum(_money(n*rows[day][code]["close"]) for code,n in shares.items())
        assert cash == bar["cash"] and _money(cash+mark) == bar["equity"], day
    assert abs(sum(p["net_pnl"] for p in positions) - (curve[-1]["equity"]-start)) < .02


def safe(*args, **kwargs):
    try:
        return simulate(*args, **kwargs)
    except IncompleteReplayInput as exc:
        return {"status":"incomplete","reason":str(exc)}


def test_dataset(label, loader, prior):
    rows,recs,risks,dividends,sources = loader(prior)
    features = ma_features(rows,{r["code"] for r in recs})
    factors = factor_features(rows,recs)
    prefix_end = SPEC["windows"][label+"_early"][1]
    prefix = factor_features({day:daily for day,daily in rows.items() if day<=prefix_end},recs)
    assert prefix == {key:value for key,value in factors.items() if value["date"]<=prefix_end}
    for rec in recs:
        rec["factors"] = factors.get(rec["id"])
    print(label, "candidates", len(recs), "heat", sum(r["heat"] is not None for r in recs), flush=True)
    missing = [r["id"] for r in recs if r["heat"] is None]
    print("missing heat", missing, flush=True)
    missing_factors = [r["id"] for r in recs if r["factors"] is None]
    print("missing factors", missing_factors, flush=True)
    output, details = {}, {}
    def run(window, sizing, profile, **kw):
        return safe(rows,recs,features,risks,dividends,window,sizing,profile,prior=prior,**kw)
    for span in ("", "_early", "_late"):
        window = SPEC["windows"][label+span]
        for sizing,profile in ARMS:
            key = sizing+"-"+profile
            result = run(window,sizing,profile)
            details[label+span+"/"+key] = result
            output.setdefault(label+span,{})[key] = result.get("stats",result)
            print(label+span,key,output[label+span][key],flush=True)
    whole = SPEC["windows"][label]
    for sensitivity, kwargs in [("double_slippage",{"costs":replace(COSTS,slippage_rate=.002)}),
                                ("locked_quantity",{"locked":True})] + ([
                                    ("exact_time",{"exact_time":True}),
                                    ("exact_time_locked",{"exact_time":True,"locked":True})
                                ] if label=="formal" else []):
        for sizing,profile in ARMS:
            key=sizing+"-"+profile
            result=run(whole,sizing,profile,**kwargs)
            output.setdefault(sensitivity,{})[key]=result.get("stats",result)
    for sizing, profile in ARMS:
        key=sizing+"-"+profile
        full=details[label+"/"+key]
        early=details[label+"_early/"+key]
        if "stats" in full and "stats" in early:
            end=SPEC["windows"][label+"_early"][1]
            assert early["curve"]==[x for x in full["curve"] if x["date"]<=end]
            assert early["events"]==[x for x in full["events"] if x["date"]<=end]
    pairs=[]; exclusions=[]
    # Independent same-buy-point tickets. Only include orders completed with
    # all four exit profiles; document failures rather than impute outcomes.
    for rec in recs:
        if rec["target_session"] > whole[1]:
            continue
        results={}
        for profile in PROFILES:
            result=safe(rows,[rec],features,risks,dividends,(rec["target_session"],whole[1]),
                        "fixed50",profile,ticket=True,prior=prior)
            results[profile]=result
        if any("stats" not in r or not r["positions"] for r in results.values()):
            exclusions.append(dict(id=rec["id"], reasons={k:r.get("reason",r.get("skipped")) for k,r in results.items()}))
            continue
        fills=[next(e for e in r["events"] if e["action"]=="buy") for r in results.values()]
        assert all(e==fills[0] for e in fills)
        pairs.append(dict(id=rec["id"], code=rec["code"], name=rec["name"], heat=rec["heat"], factors=rec["factors"], buy=fills[0],
                          results={k:r["positions"][0] for k,r in results.items()}))
    paired_metrics={}
    for profile in PROFILES:
        ps=[p["results"][profile] for p in pairs]
        closed=[p for p in ps if not p["remaining"]]
        paired_metrics[profile]=dict(count=len(ps),closed=len(closed),wins=sum(p["net_pnl"]>0 for p in closed),
                                      pnl=_money(sum(p["net_pnl"] for p in ps)),
                                      return_pct=sum(p["net_pnl"] for p in ps)/(50000*len(ps))*100 if ps else None,
                                      marked_positive=sum(p["net_pnl"]>0 for p in ps),
                                      open_losses=sum(p["net_pnl"]<0 for p in ps if p["remaining"]))
    # Descriptive factor check on the same independent entry tickets. These
    # coarse bins do not change the sizing rule or select any parameter.
    factor_bins={}
    for low,high in ((.10,.25),(.25,.40),(.40,.51)):
        ps=[p["results"]["full30"] for p in pairs if low<=p["heat"]["weight"]<high]
        closed=[p for p in ps if not p["remaining"]]
        factor_bins[f"{low:.0%}-{min(high,.50):.0%}"]=dict(count=len(ps),
            mean_budget_return_pct=sum(p["net_pnl"] for p in ps)/(50000*len(ps))*100 if ps else None,
            closed=len(closed),wins=sum(p["net_pnl"]>0 for p in closed),
            marked_positive=sum(p["net_pnl"]>0 for p in ps))
    # Descriptive Spearman correlation on the matched entry tickets, with ranks
    # averaged on ties. It measures association only; no fit or weight selection.
    def ranks(values):
        ordered=sorted(range(len(values)),key=values.__getitem__)
        result=[0.]*len(values)
        i=0
        while i<len(ordered):
            j=i+1
            while j<len(ordered) and values[ordered[j]]==values[ordered[i]]:
                j+=1
            for k in ordered[i:j]:
                result[k]=(i+j+1)/2
            i=j
        return result
    def corr(x,y):
        x,y=ranks(x),ranks(y)
        mx,my=sum(x)/len(x),sum(y)/len(y)
        dx,dy=[a-mx for a in x],[b-my for b in y]
        scale=math.sqrt(sum(a*a for a in dx)*sum(b*b for b in dy))
        return sum(a*b for a,b in zip(dx,dy))/scale if scale else None
    outcomes=[p["results"]["full30"]["net_pnl"]/50000 for p in pairs]
    association={
        "heat":corr([p["heat"]["heat"] for p in pairs],outcomes),
        **{key:corr([p["factors"][key] for p in pairs],outcomes)
           for key in ("efficiency","activity_score","atr_r","distance_to_ma17","risk_distance")},
        **{key+"_weight":corr([p["factors"]["weights"][key] for p in pairs],outcomes)
           for key in ("trend","activity","risk","combined")}
    } if pairs else {}
    return dict(metrics=output,paired=paired_metrics,pair_exclusions=exclusions,heat_missing=missing,
                factor_missing=missing_factors,association=association,
                factor_bins=factor_bins,
                heat=[{k:r[k] for k in ("id","code","signal_date","target_session","heat","factors")} for r in recs],
                hashes={str(p.relative_to(PROJECT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(sources)},
                details=details,pairs=pairs)


def main():
    prior=previous_module()
    assert abs(heat(.5,10,0)["weight"]-.1)<1e-9 and abs(heat(1,10,9)["weight"]-.5)<1e-9
    result={}
    for label,loader in [("proxy",proxy_inputs),("formal",formal_inputs)]:
        result[label]=test_dataset(label,loader,prior)
    (ROOT/"results.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    summary={k:{a:b for a,b in v.items() if a not in ("details","pairs","hashes","heat")} for k,v in result.items()}
    (ROOT/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2)+"\n")
    with (ROOT/"trades.csv").open("w",encoding="utf-8-sig",newline="") as f:
        keys=["sample","arm","id","code","name","signal_date","entry_date","entry_price","initial_quantity",
              "target_weight","actual_weight","exit_date","remaining","net_pnl","return_pct","sales"]
        writer=csv.DictWriter(f,fieldnames=keys);writer.writeheader()
        for label,data in result.items():
            for key,run in data["details"].items():
                if key.split("/")[0]!=label or "stats" not in run: continue
                for p in run["positions"]:
                    writer.writerow({"sample":label,"arm":key.split("/")[1],**{k:p[k] for k in keys[2:]}})
    print("DONE",flush=True)


if __name__=="__main__":
    main()
