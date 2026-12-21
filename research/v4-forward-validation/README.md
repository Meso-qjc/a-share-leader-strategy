# 第四版历史滚动验证（研究分支）

本目录的 `report.md`、`rolling-summary.json`、`dataset-inventory.json` 保存汇总结果；代码与规则冻结单独保留。原始行情、题材成员和私人模拟账本没有随仓库分发。使用公开来源时请遵循其数据使用条款。历史回放采用当时概念成员标签代理业务关系，缺完整公告与原始时点证据；结果全部为研究代理。正式 v0.4.0 仍在 main。

## 本地复现

在仓库根目录创建 Python 环境，安装 `numpy pandas baostock`。以下文件放在本研究目录，保持原始发布文件名称约定及哈希：

- [Qlib cn_data.zip](https://huggingface.co/datasets/joshuaxql/qlib_data/resolve/ee0fa6b/cn_data.zip)，SHA256 `50d6fbb35634eb858f0e665e4811cbcbdcaccfba1d1e0084e8b7227deae17757`。
- [Qlib manifest.json](https://huggingface.co/datasets/joshuaxql/qlib_data/resolve/ee0fa6b/manifest.json)，保存为 `qlib-manifest.json`。
- [聚宽概念2026-04-24](https://github.com/tycallen/jquant_data_sync/releases/download/data-2026-04-24/all_concepts_pit_scd.csv) 保存为 `concepts-2026-04-24.csv`；[2026-05-08版本](https://github.com/tycallen/jquant_data_sync/releases/download/data-2026-05-08/all_concepts_pit_scd.csv) 保存为 `concepts-2026-05-08.csv`；[2026-05-15版本](https://github.com/tycallen/jquant_data_sync/releases/download/data-2026-05-15/all_concepts_pit_scd.csv) 保存为 `all_concepts_pit_scd.csv`。哈希及质量检查见 `concept-audit.json`。

用 `collect_daily.py` 获取2025-10-15至11-25的优先原价数据及2026-05-06、06-01、07-15、08-10、09-15这五个与Qlib交叉核对的指定日期（每个日期指定同样的 `--start` 和 `--end` 参数）。可另外补齐2026-10-01到12-18以复现3年行情覆盖。脚本保留按日缓存及核验清单，重复运行只补缺口。

```sh
python research/v4-forward-validation/collect_daily.py --start 2025-10-15 --end 2025-11-25
python research/v4-forward-validation/collect_daily.py --start 2026-05-06 --end 2026-05-06
# 其余4个核对日期同样逐日指定起止日期
python research/v4-forward-validation/prepare_market.py
python research/v4-forward-validation/audit_concepts.py
PYTHONPATH=src python research/v4-forward-validation/scan_rolling.py
```

Qlib价格档案使用原始价、历史ST区间及已公布涨跌停价核对前收，不能还原的记录保留缺口。`verified-events.json` 保存最初回放遇到并核验的公司权益和停牌事实，非全面公告档案。两个研究执行器包含仅用于回放的固定仓位、已核现金分红、资本公积转增与明确制度价格边界；现行主模型代码不随研究改变。每个测试季度重新以10万元起步，含0.1%滑点和研究费用。当地数据修订后的金额可能不同；本次原始档案SHA见报告和质量清单。
