# 作者启发的断板退出研究（2026-12-21）

参考作者12月15日、17日、21日公开文章中对未封涨停离场、减仓、题材接替及修复的讨论，独立设计四种可测试规则。作者未公开精确执行参数，新增规则均为本项目研究假设。已读文章索引、回测汇总、局限与状态见 [研究日志](../../docs/research-log.md)。

## 本地回放

研究复用同一分支此前的 `full-profit-exit`、`context-followthrough` 及 `multifactor-weight-exit` 研究模块，使用原分析项目本地历史行情及当时明确入场路径，不分发供应商原始数据、私人账本或第三方文章全文。

```sh
export LEADER_RESEARCH_PROJECT=/path/to/a-share-phase-analyzer
env PYTHONPATH="$LEADER_RESEARCH_PROJECT/src" python3 research/author-break-board/check_exits.py
env PYTHONPATH="$LEADER_RESEARCH_PROJECT/src" python3 research/author-break-board/replay.py
```

输出为本地 `results.json`、`summary.json` 和 `trades.csv`，由Git忽略。冻结条件见 `spec.json`，历史截止2026-12-18。所有结果待独立新信号验证，main稳定版v0.3.0继续保留。
