"""Public, file-independent close-to-next-open strategy API."""

from __future__ import annotations

import datetime as dt
import math

from .execution import IncompleteReplayInput, ReplayCosts
from .paper import simulate
from .selection import _eligible, append_completed, choose, screen
from .tail_exit import Breadth
from .v4 import heat_profile, simulate_v4


def _positive(value):
    return type(value) in (float, int) and math.isfinite(value) and value > 0


def _normalize(day, code, row):
    def invalid():
        raise IncompleteReplayInput(f'{day} {code} 缺少有效行情或状态')

    name = row.get('name')
    if (not isinstance(name, str) or not name.strip() or type(row.get('st')) is not bool
            or type(row.get('tradable')) is not bool):
        invalid()
    if not all(_positive(row.get(k)) for k in ('close', 'preclose')):
        invalid()
    if row['tradable']:
        if not all(_positive(row.get(k)) for k in ('open', 'high', 'low', 'volume')):
            invalid()
        if not row['low'] <= min(row['open'], row['close']) <= max(row['open'], row['close']) <= row['high']:
            invalid()
    elif row.get('volume') != 0:
        invalid()
    return {'open': 0, 'high': 0, 'low': 0, **row,
            'st': row['st'] or 'ST' in name.upper() or '退' in name}


def _late(stamp, day, target):
    if stamp is None:
        return False  # Simulation convention: available after the signal close.
    when = dt.datetime.fromisoformat(stamp)
    if not when.tzinfo or when < dt.datetime.fromisoformat(day + 'T15:00:00+08:00'):
        raise IncompleteReplayInput(f'{day} 发布时间需要时区且应在收盘之后')
    return when >= dt.datetime.fromisoformat(target + 'T09:30:00+08:00')


def run(rows, pools, *, initial_capital=100000.0, risk_events=(), costs=None, exit_mode="v4", require_actual_publication=False, locked_quantity=False):
    """Replay a complete exchange calendar supplied as string-keyed daily rows.

    A pool has name, members, count, complete and verified_codes. Only a
    previously selected name can use the historical leader branch. Publication
    defaults to the signal close. Only supplied sessions can be filled.
    """
    if isinstance(costs, dict):
        costs = ReplayCosts(**costs)
    if costs is not None and not isinstance(costs, ReplayCosts):
        raise ValueError('费用参数应为 ReplayCosts 或字典')
    if not rows or not pools or not set(pools) <= set(rows):
        raise IncompleteReplayInput('行情或观察池日期不完整')
    if not _positive(initial_capital):
        raise ValueError('初始资金必须为正数')
    days = sorted(rows)
    first = min(pools)
    next_days = dict(zip(days, days[1:]))
    active = {}
    for day in days:
        if not isinstance(day, str) or dt.date.fromisoformat(day).isoformat() != day:
            raise ValueError('交易日必须为 YYYY-MM-DD')
        if not isinstance(rows[day], dict) or not rows[day]:
            raise IncompleteReplayInput(f'{day} 空行情')
        active[day] = {code: _normalize(day, code, row)
                       for code, row in rows[day].items() if _eligible(code)}

    risk_events = list(risk_events)
    for event in risk_events:
        if (event['signal_date'] not in next_days or next_days[event['signal_date']] != event['execution_day']
                or not isinstance(event['codes'], list) or not event.get('detail')
                or any(not _eligible(code) for code in event['codes'])):
            raise ValueError('风险事件需注明原因并按下一个交易日生效')

    histories, prior = {}, set()
    decisions, recommendations, snapshots = [], [], {}
    previous = None
    for day in days:
        daily = active[day]
        append_completed(histories, dt.date.fromisoformat(day), daily)
        if day >= first:
            blocked = set()
            for event in risk_events:
                if event['signal_date'] == day:
                    blocked.update(event['codes'] or daily.keys())
            audits, candidates = [], []
            names = set()
            for pool in pools.get(day, ()):
                name = pool['name']
                if not name or name in names:
                    raise ValueError(f'{day} 题材名称不能为空或重复')
                names.add(name)
                audit, picks = screen(pool, daily, histories, prior, blocked)
                audits.append(audit)
                candidates.extend(picks)
                if audit['complete'] and audit['valid']:
                    breadth = Breadth(name, audit['up'], audit['valid'], previous)
                    snapshots[day, name] = (set(pool['members']), breadth)
            picks = choose(candidates)
            target = next_days.get(day)
            decisions.append(dict(date=day, candidates=picks, pools=audits,
                                  coverage_complete=bool(audits) and all(
                                      a['complete'] and a['valid'] and not a['history_gaps'] for a in audits)))
            if target:
                for rank, pick in enumerate(picks, 1):
                    code = pick['code']
                    late = _late(pick['published_at'], day, target)
                    if not late and (not require_actual_publication or pick['published_at']):
                        prior.add(code)
                    rec = dict(
                        id=f'{day}-{code}', code=code, name=pick['name'], rank=rank,
                        signal_date=day, target_session=target, source_report=pick['pool'],
                        publication_too_late=late)
                    if exit_mode == 'v4':
                        support = next(a for a in audits if a['name'] == pick['pool'])
                        heat = heat_profile(support['up']/support['valid'], support['valid'],
                                            len(support['strong']) - int(code in support['strong']))
                        rec.update(explicit_publication=pick['published_at'], heat=heat)
                    recommendations.append(rec)
        previous = day

    breadth_by_entry = {}
    for rec in recommendations:
        breadth_by_entry[rec['id']] = {
            day: breadth for (day, name), (members, breadth) in snapshots.items()
            if name == rec['source_report'] and day >= rec['target_session'] and rec['code'] in members}
    if exit_mode == 'v4':
        result = simulate_v4(active, recommendations, as_of=days[-1], initial_capital=initial_capital,
                             costs=costs, start=first, risk_events=risk_events,
                             exact_publication=require_actual_publication, locked=locked_quantity)
        for rec in recommendations:
            rec['v4_factors'] = result['signal_factors'].get(rec['id'])
    else:
        if require_actual_publication or locked_quantity:
            raise ValueError('实际发布时间及事前锁量选项只用于第四版')
        result = simulate(active, recommendations, as_of=days[-1], initial_capital=initial_capital,
                          costs=costs, start=first, risk_events=risk_events, theme_breadth=breadth_by_entry,
                          exit_mode=exit_mode)
    return dict(result, decisions=decisions, recommendations=recommendations, exit_mode=exit_mode)
