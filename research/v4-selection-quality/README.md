# 第四版选股质量与分批趋势止盈研究

本研究分支包含冻结规则、结果和复现代码。请阅读[研究报告](report.md)。所有账户使用原文技术闸门的完整题材历史代理、已完成日线、可核限价及权益。实际正式候选另作小样本复核。没有达到冻结采用标准的方案。

## 本地复现

准备前置[三年历史数据研究](https://github.com/Meso-qjc/a-share-leader-strategy/tree/research/v4-forward-validation)及[此前入场退出研究](https://github.com/Meso-qjc/a-share-leader-strategy/tree/research/v4-entry-exit)的独立本地目录。按前置README下载有权使用的原始行情、三个概念档案，运行相应数据准备、历史筛选及严格130概念子集重建。使用 Python、numpy、pandas，`PYTHONPATH` 指向历史研究分支的 `src`。以下两路径均指前一个研究分支的**研究子目录**。

```sh
export PYTHONPATH=/path/to/forward-validation-repo/src
python research/v4-selection-quality/scan_quality.py --baseline-dir /path/to/forward-validation-repo/research/v4-forward-validation
python research/v4-selection-quality/run_quality.py --baseline-dir /path/to/forward-validation-repo/research/v4-forward-validation --prior-research-dir /path/to/entry-exit-repo/research/v4-entry-exit
python research/v4-selection-quality/selection_marks.py --baseline-dir /path/to/forward-validation-repo/research/v4-forward-validation --prior-research-dir /path/to/entry-exit-repo/research/v4-entry-exit
python research/v4-selection-quality/verify_quality.py --prior-research-dir /path/to/entry-exit-repo/research/v4-entry-exit
python research/v4-selection-quality/test_quality.py
```

`scan_quality.py` 原始资格筛选与上一轮验证信号逐条比对，按同日历史对象缓存计算，输出本地可审计候选文件。`partial_engine.py` 复用公开第四版研究执行逻辑，新增研究专用的一次分批和趋势尾仓。固定窗口320组全部完整，56组原版与此前跳空对照结果一致，320组在公开执行代码环境中逐字段复现。7项量价、题材、排名、手数、T+1与分批逻辑测试通过。

真实档案补充需要拥有本地分析器项目及原始已归档正式推荐、题材核验与逐日行情数据。在分析器环境内执行 `formal_quality.py --baseline-dir /path/to/forward-validation --project /path/to/a-share-phase-analyzer`，使用相同候选的真实发布时间。其40个窗口汇总可见 `formal-results.json`，完整因子共同子样本仅12条及时真实推荐，证据有限。供应商原始数据、候选与逐笔成交均保留本地；公开目录提供规则、自有研究代码、汇总和公开公告事实。
