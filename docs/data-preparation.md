# 数据准备与每日更新

[公开模拟看板](https://leader-strategy-desk.vercel.app) 展示收盘复盘、模拟收益、持仓和交易记录。

## 直接运行

仓库内的 `examples/replay-input.json` 是可以直接交给 `--input` 的完整虚构回放数据。它覆盖第四版风险仓位、ATR及MA17退出检查；使用 `--exit-mode ma17` 可复现旧版分批、题材退潮和两仓占用。

```sh
env PYTHONPATH=src python3 -m a_share_leader --input examples/replay-input.json --json > result.json
```

真实行情和供应商概念档案按其数据使用条款保存在研究者本地，以下程序生成真实回放 JSON。MIT 许可证适用于项目软件及自制样例。

## 利用原项目已保存的历史资料

`build --archive` 接受原研究项目根目录，读取 `output/leader/research` 的 prepared 缓存、完成收盘快照、真实未复权批量日线、完整概念分页及当时已记录的业务证据。缺日仅使用真实补档。通过已公告停牌信息及最后可核收盘价保留非交易估值。可用 `--calendar` 导入实际交易日的 JSON 日期数组独立检查交易日缺口。

```sh
python3 scripts/prepare_replay_input.py build \
  --archive ../a-share-phase-analyzer \
  --start 2026-09-01 --signal-start 2026-12-14 --end 2026-12-16 \
  --output data/replay.json
env PYTHONPATH=src python3 -m a_share_leader --input data/replay.json --json > result.json
```

可用 `--themes` 缩小观察池范围。程序在输出旁生成 `replay.meta.json`，记录真实覆盖、数据缺口和输入文件 SHA256。归档回放的业务核验仅限当时报表保存的已核对象和助攻，使用实际发布时间。开源引擎严格处理缺日，历史结果可能与人工复盘存在差异。

公开包附带 [12 月 14–16 日已核业务示例](../examples/verified-business-2026-12.json)，包含真实业务关联代码、公司披露链接和实际发布时间。这是自有研究记录，可配合相应日期完整题材快照使用，其中 15 日决策迟于次日开盘发布。

本地实际输入已于 2026-12-17 完成验证，覆盖 2026-09-01 至 12-16 共 71 个交易日、4,011 个代码、284,272 条日线，信号区间为 12-14 至 12-16。11-25 缺口通过 BaoStock 单日历史补档核实。已核业务仅覆盖部分股票，日线缺口未填造，回放结果取决于当时资料覆盖。

## 自己下载数据并每日增量更新

```sh
python3 -m pip install -r requirements-data.txt
```

通过 BaoStock 官方 API 下载交易日历、每日未复权行情及历史证券名。按原研究项目采用的公开概念节点完整分页方法在当前实际交易日收盘后采集成员。使用自己有权访问的数据源，遵守服务访问规则。如接口失败，可从其他合法来源导入相同格式的完整快照。

```sh
python3 scripts/prepare_replay_input.py capture \
  --date YYYY-MM-DD --snapshots data/snapshots \
  --themes 人形机器人 汽车芯片 算力概念
```

- 将日期替换为北京时间当天交易日，15:00 后执行。程序核对交易日历及成员总数、分页、去重，保存实际采集时点。
- 每天保存该日快照。历史题材回放必须使用当日已有的成员记录。
- 按 [review-checks.json](../examples/review-checks.json) 格式另存业务和风险核验，逐日、逐题材填写经公司披露核实的标的与助攻代码、实际发布时间、来源。未经核实的代码留空。全体有效成员均用于广度统计。
- 题材快照文件命名为 `YYYY-MM-DD-concept-members-verified.json`，可导入自己的数据源。

准备初次回测所需的预热日期，至少保留首个信号日前 40 个市场交易日。以后只需延长结束日期、保存新概念快照并更新公开业务证据，既有的 BaoStock 日线缓存直接复用。

```sh
python3 scripts/prepare_replay_input.py build --download \
  --snapshots data/snapshots --checks data/review-checks.json \
  --start 2026-09-01 --signal-start 2026-12-14 --end 2026-12-16 \
  --cache data/cache --output data/replay.json
env PYTHONPATH=src python3 -m a_share_leader --input data/replay.json --json > result.json
```

上述日期用于说明历史区间。实际运行需要相应的历史题材快照。日线未公布时等数据实际发布后重试。缺失快照的交易日明确记录覆盖未知。末日信号等待下一交易日数据才能回放成交。不同地区的网络与数据源更新时点会影响可用性。

### 题材快照文件格式

```json
{
  "date": "2024-07-02",
  "captured_at": "2024-07-02T16:01:00+08:00",
  "sectors": {
    "合成题材": {
      "node": "example",
      "source_member_count": 3,
      "codes": ["605991", "301991", "605992"],
      "pages": [{"page": 1, "rows": 3}],
      "duplicate_count": 0,
      "complete": true
    }
  },
  "errors": []
}
```

此处为虚构的输入结构演示。实际导入须保留成员总数与当时的日期证据。遇到概念资料冲突、缺失、日线断档或未核权益时，引擎会按相应的资料缺口处理。

## 数据来源

- [BaoStock 日线批量接口](https://baostock.com/mainContent?file=DailyUpdates.md)
- [BaoStock 平台及访问规则](https://baostock.com/)
- [新浪财经数据使用说明](https://finance.sina.cn/app/SFAuser.shtml)
- [上交所交易日历](https://www.sse.com.cn/disclosure/dealinstruc/closed/)
