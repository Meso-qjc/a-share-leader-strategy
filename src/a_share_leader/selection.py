"""Select at most two companies from dated, complete theme membership."""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import replace
from decimal import Decimal
from typing import Any

from .indicators import rolling_sma
from .leader_entry_rules import explicit_article_entry
from .leader_patterns import _limit, detect_leader_patterns
from .models import Bar
from .execution import is_sh_sz_a_share, security


def limit_history(bars: list[Bar], code: str) -> dict[str, Any]:
    flags = [bar.close/previous.close-1 >= (_limit(code)-0.25)/100
             for previous, bar in zip(bars, bars[1:]) if previous.close > 0]
    streak = 0
    for flag in reversed(flags):
        if not flag:
            break
        streak += 1
    run = longest = 0
    for flag in flags[-20:]:
        run = run+1 if flag else 0
        longest = max(longest, run)
    return {"streak": streak, "max_streak_20": longest,
            "one_price_limit_days_3": sum(flag and bar.high == bar.low for bar, flag in zip(bars[-3:], flags[-3:])),
            "shrinking_limit_streak": bool(streak >= 2 and bars[-1].volume < bars[-2].volume*0.8)}


def _trend(bars: list[Bar]) -> dict[str, Any]:
    closes = [bar.close for bar in bars]
    if len(closes) < 20 or any(not math.isfinite(close) or close <= 0 for close in closes):
        return {"rising": False, "ma5": None, "ma10": None, "return20_pct": None}
    ma5, ma10 = rolling_sma(closes, 5), rolling_sma(closes, 10)
    rising = bool(len(bars) >= 20 and closes[-1] >= ma10[-1] and ma5[-1] >= ma10[-1] and ma10[-1] > ma10[-4])
    return {"rising": rising, "ma5": ma5[-1], "ma10": ma10[-1],
            "return20_pct": (closes[-1]/closes[-21]-1)*100 if len(closes) > 20 else None}


def append_completed(histories, day, daily):
    """Only a reported halt preserves continuity across a non-trading bar."""
    for code in histories.keys() - daily.keys():
        del histories[code]
    for code, row in daily.items():
        if not row['tradable']:
            continue
        history = histories.setdefault(code, [])
        if history and abs(history[-1].close - row['preclose']) > .00001:
            ratio = row['preclose'] / history[-1].close
            history[:] = [replace(b, open=b.open*ratio, high=b.high*ratio,
                                  low=b.low*ratio, close=b.close*ratio) for b in history]
        history.append(Bar(day, *(row[k] for k in ('open', 'high', 'low', 'close', 'volume'))))


def _eligible(code):
    return isinstance(code, str) and code.isascii() and is_sh_sz_a_share(security(code))


def _move(row):
    # A change of exactly 3%, 6%, -5% or -10% must be classified consistently.
    p = Decimal(str(row['preclose']))
    return float((Decimal(str(row['close'])) - p) * 100 / p)


def assess_pool(pool, daily, histories):
    members = pool['members']
    if (pool.get('complete') is not True or not isinstance(members, list) or not members
            or any(not isinstance(c, str) or not c.isascii() or len(c) != 6 or not c.isdigit() for c in members)
            or type(pool.get('count')) is not int or len(members) != pool['count']
            or len(members) != len(set(members))):
        return {'name': pool['name'], 'complete': False, 'reason': '成员不完整或重复'}, {}
    stocks = {c for c in members if _eligible(c)}
    missing = sorted(stocks - daily.keys())
    if missing:
        return {'name': pool['name'], 'complete': False, 'reason': '行情缺失', 'missing': missing}, {}
    active = sorted(c for c in stocks if daily[c]['tradable'] and not daily[c]['st'])
    moves = {c: _move(daily[c]) for c in active}
    up = sum(m > 0 for m in moves.values())
    negative = sum(m <= -_limit(c)/2 for c, m in moves.items())
    strong = [c for c, m in moves.items() if m >= _limit(c)*.30]
    limit_up = [c for c, m in moves.items() if m >= _limit(c)-.25]
    gaps = [c for c in active if len(histories.get(c, ())) < 41]
    valid = len(active)
    support = dict(name=pool['name'], complete=True, valid=valid, up=up, strong=strong,
                   limit_up=limit_up, one_price=[c for c in limit_up if daily[c]['low'] == daily[c]['high']],
                   negative=negative, history_complete=valid-len(gaps), history_gaps=gaps,
                   passes=bool(valid and not gaps and 2*up >= valid and 10*negative < valid and len(strong) >= 3))
    return support, moves


def screen(pool, daily, histories, prior, blocked):
    """Rank all eligible peers first, then verify the actual business relationship."""
    support, moves = assess_pool(pool, daily, histories)
    selected = []
    if not support.get('passes'):
        return support, selected
    if not isinstance(pool.get('verified_codes', []), list):
        raise ValueError('题材业务核验代码必须使用列表')
    verified = set(pool.get('verified_codes', []))
    stats = {c: (limit_history(histories[c], c), _trend(histories[c])) for c in moves}

    def rank(c):
        history, trend = stats[c]
        return -history['streak'], -trend['return20_pct'], -moves[c]/_limit(c), c

    fronts = {}
    for code in sorted(moves, key=rank):
        fronts.setdefault(str(int(_limit(code))), code)
    support['fronts'] = fronts
    rejected = support['excluded'] = {}
    for code in sorted(set(fronts.values()) | (set(moves) & prior)):
        history, trend = stats[code]
        bars = histories[code]
        tech = detect_leader_patterns(bars, code, as_of=bars[-1].date+dt.timedelta(days=1),
                                      sector_up_ratio=support['up']/support['valid'])
        pullback = history['max_streak_20'] >= 2 and (
            tech['ma10_pullback']['confirmed'] or tech['dual_yang']['confirmed'])
        near = bool(pullback and tech['atr14'] and abs(bars[-1].close-tech['ma10']) <= .5*tech['atr14'])
        gate = explicit_article_entry(history, tech, near_support=near)
        front = code in fronts.values()
        assists = [c for c in support['strong'] if c != code and c in verified]
        reasons = []
        if code in blocked:
            reasons.append('已确认重大风险')
        if code not in verified or len(assists) < 2:
            reasons.append('标的或两只同题材强势助攻缺少业务核实')
        if not (front or (code in prior and pullback)):
            reasons.append('不满足前排或已确认历史龙头回踩')
        if not trend['rising'] or tech['ma10_break']['level'] in {'watch', 'confirmed'}:
            reasons.append('缺少上涨趋势')
        if history['one_price_limit_days_3'] >= 2 or code in support['one_price']:
            reasons.append('当日一字或近三日多次一字')
        if history['shrinking_limit_streak'] and not (
                tech['continuous_volume']['confirmed'] or tech['violent_washout']['confirmed']):
            reasons.append('缩量连板缺乏换手或收复证据')
        if not gate['allowed']:
            reasons.append(gate['reason'])
        if reasons:
            rejected[code] = reasons
            continue
        selected.append(dict(code=code, name=daily[code]['name'], pool=pool['name'],
                             close=bars[-1].close, low=bars[-1].low, assists=assists,
                             is_group_front=front, prior_identity=code in prior, near_support=near,
                             history=history, trend=trend, technical_patterns=tech,
                             article_entry=gate, published_at=pool.get('published_at')))
    return support, selected


def choose(candidates):
    """Resolve overlapping pools without replacing a rejected leader by a peer."""
    ranked = sorted(candidates, key=lambda c: (
        -c['article_entry']['priority'], -_limit(c['code']), -c['history']['streak'],
        -c['trend']['return20_pct'], c['code']))
    unique = {}
    for item in ranked:
        unique.setdefault(item['code'], item)
    return list(unique.values())[:2]
