# 第四版入场与退出研究（2026-12-22）

阅读 [研究报告](report.md)、[冻结配方](spec.json) 和 [账户窗口汇总](results.json)。本轮共270个完整账户窗口，全部研究配方在本地回放，历史概念与技术代理结果仍存在题材真实性、时点及公告覆盖局限。生产策略、正式账户取自已生效v0.4.0。

## 可复现流程

依赖 [此前长历史研究分支](https://github.com/Meso-qjc/a-share-leader-strategy/tree/research/v4-forward-validation) 的已准备市场数组、三份概念发布及扫描信号。按该分支 README 下载并核验来源，运行其数据处理及扫描脚本。原始行情、概念成员、逐笔交割和私人正式候选档案均由具备使用权限者本地取得。当前冻结结果的历史范围为2024年7月至2026年3月的7个测试季度，市场数据预热始于2023年10月。

从本研究分支目录指定前一研究目录的绝对路径，`PYTHONPATH` 指向前一分支的 `src` 以复用此前公开执行器。依赖 Python、numpy、pandas。`prepare_strict_reference.py` 可根据同三份原始概念归档重建130概念严格子集，`--scan` 运行上轮相应冻结筛选和基准复算。仅在严格参考目录还不存在时执行。

```sh
python research/v4-entry-exit/prepare_strict_reference.py --baseline-dir /path/to/prior/research/v4-forward-validation --output /path/to/prior/research/v4-forward-validation/strict-130-reference --scan
PYTHONPATH=/path/to/prior/src python research/v4-entry-exit/run_experiments.py --baseline-dir /path/to/prior/research/v4-forward-validation --sample all
PYTHONPATH=/path/to/prior/src python research/v4-entry-exit/diagnose.py --baseline-dir /path/to/prior/research/v4-forward-validation --all
PYTHONPATH=/path/to/prior/src python research/v4-entry-exit/signal_followthrough.py --baseline-dir /path/to/prior/research/v4-forward-validation
python research/v4-entry-exit/verify_results.py --baseline-dir /path/to/prior/research/v4-forward-validation
python research/v4-entry-exit/test_experiments.py
```

历史两个概念范围的252个窗口在此前公开源码上复算，与本地回放逐项一致。另18个正式候选档案窗口依赖私人本地项目的 `leader_paper` 输入及已保存正式推荐、准确发布时间、真实公司权益，使用 `--sample all --formal-project /path/to/a-share-phase-analyzer`。公开汇总包含这18组结果，独立重建正式档案需要同样的合法可用输入。脚本输出 `*-local.json` 为自有研究期间的逐笔结果，仅保存本地。

研究引擎在独立模块加载原第四版执行逻辑，保持税费、T+1、限价、停牌处理及资金约束一致。入场检查只使用开盘已知价格或前一完成日线；退出只使用完成收盘。附加事件以公开公告核对，阈值没有依据后四季度结果重新搜索。
