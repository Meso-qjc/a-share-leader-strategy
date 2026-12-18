# 市场环境仓位与跟随退出研究

承接同一研究分支的多因子及ATR试验，使用原分析项目中的历史行情和已经归档的条件候选。首次运行前固定 `spec.json` 中11组；完成首轮后另行冻结 `band-spec.json` 中6组止盈对照。研究结论及局限见 [研究日志](../../docs/research-log.md)。

## 本地复现

在开源仓库的研究分支 checkout 中，设置 `LEADER_RESEARCH_PROJECT` 为已有本地分析项目路径。历史行情、概念成员及权利核验数据须在该项目本地具备相应使用权限；本分支只公开代码、配方和研究汇总。

```sh
export LEADER_RESEARCH_PROJECT=/path/to/a-share-phase-analyzer
env PYTHONPATH="$LEADER_RESEARCH_PROJECT/src" python3 research/context-followthrough/check_exits.py
env PYTHONPATH="$LEADER_RESEARCH_PROJECT/src" python3 research/context-followthrough/replay.py
env PYTHONPATH="$LEADER_RESEARCH_PROJECT/src" python3 research/context-followthrough/run_band_targets.py
```

结果写入当前研究目录下 `results.json`、`summary.json`、`trades.csv` 和 `band-targets/`。这些本地生成物含相关行情及交割细节，Git忽略它们。两次试验均包含原MA17、30%全退基准，保留费用、开盘成交限制、实际发布时间检查和现金守恒校验。

## 前瞻

`forward-plan.json` 在观察历史结果后冻结，使用从2026-12-21起的首次新正式信号。按截至已完成收盘日运行以下命令。缺失必要的会话、正式决策、行情或权益数据时如实返回错误或披露缺口。

```sh
env PYTHONPATH="$LEADER_RESEARCH_PROJECT/src" python3 research/context-followthrough/run_forward.py --as-of YYYY-MM-DD
```

前瞻计划当前尚无新数据，全部方案待验证。稳定版本v0.3.0以及每日在用的模拟策略维持原先确认版本。
