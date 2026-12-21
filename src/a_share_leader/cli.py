"""Offline JSON replay and deterministic, entirely synthetic walkthrough."""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
from pathlib import Path

from . import ReplayCosts, run


def demo_input() -> dict:
    """Two entries, one skipped signal, a profit exit and a trend exit."""
    names = {"605991": "样例甲", "301991": "样例乙", "605992": "样例丙"}
    # Each pair is (open, close). After the flat warm-up bars, the third
    # stock qualifies one session after the others.
    sequence = [
        ((10, 11), (10, 12), (10, 10)),
        ((11, 12.10), (12, 14.40), (10, 11)),
        ((12, 13), (14.44, 15.55), (11, 12.10)),
        ((13, 13.50), (15, 13.50), (12.10, 12)),
        ((13.50, 13.80), (13.40, 11.20), (12, 11.90)),
        ((13.70, 13.20), (11, 9.50), (11.90, 11.85)),
        ((13, 13.10), (9.50, 9.25), (11.85, 11.80)),
        ((13.20, 13.20), (9.10, 9.20), (11.80, 11.80)),
    ]
    rows, pools = {}, {}
    previous = dict.fromkeys(names, 10)
    date = dt.date(2024, 5, 6)
    for i, quotes in enumerate([((10, 10),) * 3] * 39 + sequence):
        while date.weekday() >= 5 or date == dt.date(2024, 6, 10):
            date += dt.timedelta(days=1)
        day = date.isoformat()
        rows[day] = {}
        for code, (opening, close) in zip(names, quotes):
            rows[day][code] = dict(
                name=names[code], open=opening, close=close,
                high=max(opening, close), low=round(min(opening, close) - 0.05, 2),
                preclose=previous[code], volume=250000 if 39 <= i <= 41 else 100000,
                st=False, tradable=True,
            )
            previous[code] = close
        if i >= 40:
            pools[day] = [dict(name="合成题材", members=list(names), count=len(names),
                               complete=True, verified_codes=list(names))]
        date += dt.timedelta(days=1)
    return {"rows": rows, "pools": pools, "initial_capital": 100000}


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"JSON 字段重复 {key}")
        value[key] = item
    return value


def _invalid_number(value):
    raise ValueError(f"数值无效 {value}")


def _print_summary(result: dict) -> None:
    print("离线模拟 · 收盘信号，下一交易日开盘价代理成交")
    timeline = []
    for decision in result["decisions"]:
        if not decision["coverage_complete"]:
            timeline.append((decision["date"], 1, "部分题材或日线资料不全，详见 JSON 的 pools"))
        for item in decision["candidates"]:
            timeline.append((decision["date"], 1,
                             f"候选  {item['name']} {item['code']}  {item['pool']}"))
    labels = {"buy": "买入", "sell": "卖出", "sell_blocked": "卖出受阻"}
    for event in result["execution_log"]:
        action = event["action"]
        order = labels.get(action, action)
        if action in ("buy", "sell"):
            order += f" {event['quantity']} 股 × {event['price']:.2f} 元"
        reason = "" if action == "buy" else event.get("detail") or event.get("reason", "")
        timeline.append((event["date"], 0, f"{event['name']}  {order}  {reason}".rstrip()))
    for item in result["unfilled_recommendations"]:
        timeline.append((item["target_session"], 0, f"跳过  {item['name']}  {item['reason']}"))
    for day, closing, line in sorted(timeline, key=lambda record: record[:2]):
        print(day, "收盘" if closing else "开盘", line)
    metrics = result["metrics"]
    win_rate = "暂无已平仓交易" if metrics["win_rate_pct"] is None else (
        f"{metrics['win_rate_pct']:.2f}%（{metrics['wins']}/{metrics['closed']}）")
    print(f"平仓胜率 {win_rate}  最大回撤 {metrics['max_drawdown_pct']:.2f}%")
    print(f"持仓 {len(result['open_positions'])}  已平仓 {len(result['closed_positions'])}  "
          f"费用 {result['fees']:,.2f} 元  总资产 {result['total_assets']:,.2f} 元  "
          f"累计收益率 {result['portfolio_return_pct']:+.2f}%")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="龙头策略离线回放，默认运行虚构样例。")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--example", action="store_true", help="打印示例 JSON 输入并退出")
    source.add_argument("--input", type=Path, metavar="PATH", help="读取本地 UTF-8 JSON 文件")
    parser.add_argument("--json", action="store_true", help="打印完整 JSON 回放结果")
    parser.add_argument("--exit-mode", choices=("v4", "ma17", "hold30"), help="默认第四版；ma17及hold30保留为旧回放选项")
    parser.add_argument("--require-actual-publication", action="store_true", help="第四版仅回放有实际发布时间且在目标开盘前发布的信号")
    parser.add_argument("--locked-quantity", action="store_true", help="第四版以信号收盘的下一日涨停参考价事前锁量")
    args = parser.parse_args(argv)
    try:
        if args.example:
            print(json.dumps(demo_input(), ensure_ascii=False, indent=2))
            return 0
        if args.input:
            payload = json.loads(args.input.read_text(encoding="utf-8"),
                                 object_pairs_hook=_unique, parse_constant=_invalid_number)
            if not isinstance(payload, dict):
                raise ValueError("输入的最外层应为 JSON 对象")
            if "costs" in payload:
                costs = ReplayCosts(**payload["costs"])
                if not all(type(v) in (float, int) and math.isfinite(v) and v >= 0
                           for v in vars(costs).values()) or costs.slippage_rate >= 1:
                    raise ValueError("费用参数应为非负数，滑点率须小于 1")
                payload["costs"] = costs
        else:
            payload = demo_input()
        if args.exit_mode:
            payload["exit_mode"] = args.exit_mode
        if args.require_actual_publication:
            payload["require_actual_publication"] = True
        if args.locked_quantity:
            payload["locked_quantity"] = True
        result = run(**payload)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        else:
            if args.input is None:
                print("虚构示例 · 所有代码、价格及题材仅用于检验程序行为")
            _print_summary(result)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, ArithmeticError) as error:
        parser.error(f"无法完成回放，{error}")
    return 0
