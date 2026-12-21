# 清仓止盈研究（2026-12-21）

承接同一分支的仓位与跟随退出研究。全清试验在首轮前冻结六种新规则和五个对照，首减25%＋清尾仓的独立研究在观察首轮后另行冻结四种方案。两轮均采用固定10%及前轮环境权重，最大五仓，入场和MA17退出沿用已有研究。

研究条件见 `spec.json`、`tail-spec.json`，汇总、样本局限和采用状态见 [研究日志](../../docs/research-log.md)。真实逐日行情及完整逐笔回放由本地原分析项目提供。当前只公开自有研究程序、研究配方及汇总指标。

## 本地复现

在此研究分支 checkout 中将 `LEADER_RESEARCH_PROJECT` 设置为已有原分析项目的绝对路径，再执行：

```sh
export LEADER_RESEARCH_PROJECT=/path/to/a-share-phase-analyzer
env PYTHONPATH="$LEADER_RESEARCH_PROJECT/src" python3 research/full-profit-exit/check_exits.py
env PYTHONPATH="$LEADER_RESEARCH_PROJECT/src" python3 research/full-profit-exit/replay.py
env PYTHONPATH="$LEADER_RESEARCH_PROJECT/src" python3 research/full-profit-exit/run_tail.py
env PYTHONPATH="$LEADER_RESEARCH_PROJECT/src" python3 research/full-profit-exit/diagnose_reach.py
```

结果写入该研究目录的 `results.json`、`summary.json`、`trades.csv`、`tail-study/` 和 `reach-diagnostics.json`。这些生成物保留在本地并由Git忽略。

## 前瞻验证

`forward-plan.json` 预注册从12月21日收盘起的未来正式推荐对照。历史回测截止12月18日，前瞻尚无新信号。以实际完成收盘日为截止，另行运行：

```sh
env PYTHONPATH="$LEADER_RESEARCH_PROJECT/src" python3 research/full-profit-exit/run_forward.py --as-of YYYY-MM-DD
```

缺失关键行情及正式决策档案时报告缺口。正式模型main保持v0.3.0，试验结果供后续审核。
