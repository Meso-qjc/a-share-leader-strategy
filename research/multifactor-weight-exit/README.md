# 多因子仓位与 ATR 退出研究

本分支以稳定 v0.3.0 为基线，保存 2026-12-18 已完成的多因子研究程序。五只持仓上限、10%–50%单笔预算、20%开仓现金预留；比较固定预算、题材热度、上行趋势效率、成交活跃度、风险距离与组合因子，并对照 MA17、ATR 初始止损、30% 全退/减半及 2R 全退。完整试验、诊断及采用状态见 [研究日志](../../docs/research-log.md#2026-12-18--多因子仓位与atr退出)。

## 本地历史复现

本研究程序复用原分析项目的 `a_share_phase_analyzer` 模块、冻结的历史行业代理、当时归档的正式候选及概念成员、公开来源已核的现金分红和停牌记录。需要已有本地分析项目与该研究使用的历史输入。所有实际行情数据和详细成交记录留在本地；本仓库的标准 `examples/replay-input.json` 仍可运行稳定包示例。

在本研究分支 checkout 中执行以下命令，`LEADER_RESEARCH_PROJECT` 指向已有分析项目。

```sh
export LEADER_RESEARCH_PROJECT=/path/to/a-share-phase-analyzer
env PYTHONPATH="$LEADER_RESEARCH_PROJECT/src" python3 research/multifactor-weight-exit/replay.py
env PYTHONPATH="$LEADER_RESEARCH_PROJECT/src" python3 research/multifactor-weight-exit/diagnostics.py
```

- `spec.json` 为运行前冻结的主研究配方；`diagnostics-spec.json` 描述追加的固定10%预算及早期窗口诊断。
- `replay.py` 和 `diagnostics.py` 源自本地已核研究，研究输入与结果路径独立。将生成 `results.json`、`summary.json`、`trades.csv` 与 `diagnostics.json`，这些生成物由 Git 忽略。
- 行业代理与正式推荐回放、已平仓胜率及组合净收益各有明确口径。当前研究尚无独立前瞻有效性验证。

后续改动继续在本分支开发和提交。只有选定方案获用户明确批准后，才将指定的功能、数据接口与测试整合至 `main` 并发布新稳定版本。
