# 历史正式推荐、题材统计与回放数据准备

截至 2026-12-17。这是原项目的真实历史研究归档及可复现流程。用户已确认优先公开可合法共享的内容。自有推荐、业务核验、题材统计和模拟交易记录已随本分支发布。供应商原始日线和完整概念成员序列根据数据使用条件保存于本地；通过 BaoStock 官方 API 可以自行下载真实未复权日线。历史概念成员需由当日已取得且有权使用的完整快照提供。[新浪财经数据使用规范](https://finance.sina.cn/app/SFAuser.shtml) · [BaoStock 每日更新接口](https://baostock.com/mainContent?file=DailyUpdates.md)

## 公开数据文件

| 文件 | 实际内容 |
|---|---|
| [recommendations.json](recommendations.json) | 43 个正式复盘交易日，40 日有归档（38份JSON、2份明确零候选的Markdown记录），19 个有候选的日期共34条正式条件推荐。保留顺位、目标交易日、时间证据类别、入场条目、已核助攻、业务和风险证据；缺档为 null |
| [verified-business.json](verified-business.json) | 14 个日期当时已记录且带实际发布时间的同题材业务核验，来源链接及已确认风险事件 |
| [topic-audits.json](topic-audits.json) | 43 日逐日题材覆盖记录，34 日共1,470条已核统计行，包括上涨、有效成员、强势、涨停、一字和严重负反馈等已有指标；缺失值为 null |
| [verified-theme-breadth.json](verified-theme-breadth.json) | 30 条正式推荐在之后实际已核同题材成员身份和广度的274条日期记录，供尾仓规则使用 |
| [paper-simulation.json](paper-simulation.json) | 原每日模拟策略的12条交割事件、逐日权益及费用，无真实账户成交 |
| [multifactor-simulated-trades.csv](multifactor-simulated-trades.csv) | 2026-12-18 多因子研究的383笔组合模拟持仓记录，含正式推荐与行业代理样本、各方案实际买卖时间、模拟成交价及净收益 |
| [calendar.json](calendar.json) | 155个实际交易日的日历（2026-05-06—12-17），含预热窗口 |
| [manifest.json](manifest.json) · [validation.json](validation.json) | 本地实际输入覆盖、缺口与核验结果 |

11月30日、12月1日、12月3日缺同时点正式复盘归档。34条候选中28条保存实际发布时间，5条仅有生成时间，1条缺可核时间；11月23日、12月15日共4条候选迟发。默认固定买点回放要求实际发布时间，历史时间代理需显式启用。47条公开业务及风险来源链接记录在推荐归档中。

## 直接使用真实行情复测历史推荐

本工具固定实际归档的推荐股及目标日，可检验持仓和退出逻辑。通过官方 API 下载时，默认保存推荐及原助攻股票的真实逐日行情，加 `--all-market` 可将全部符合沪深A股范围的报价保存至本地。逐日数据缓存避免重复请求，实际输出受服务数据覆盖制约。

```sh
python3 -m pip install -r requirements-data.txt
env PYTHONPATH=src python3 scripts/replay_archived_recommendations.py \
  --download --save-rows data/cache/historical-rows.json \
  --output data/cache/replay-result.json
```

已有完整回放输入或本地历史日线时，直接使用 `--input`。例如进行30%一次清仓历史试验（选项含义见主README）：

```sh
env PYTHONPATH=src python3 scripts/replay_archived_recommendations.py \
  --input data/cache/historical-rows.json --exit-mode hold30 \
  --output data/cache/hold30-result.json
```

可用 `--include-legacy` 重放早期缺实际发布时间的研究代理，并输出相应时点口径；固定候选的全段回放采用公开引擎的当前退出规则，和每天当时实际生效的模拟账本有区别。用户可以在本分支继续实现五仓或新的止盈止损策略。研究结果须说明缺失报告、数据完整性和时间证据。

## 完整历史输入及全市场重新选股

本地已经整理 807,866 条真实日线、5,243 个不同证券代码、155 个交易日；保存 58 份日期化成员快照版本，其中32个信号日具有至少一个可核日期、分页、去重及成员总数的完整观察池，合计1,353个已核池日记录。共有11日缺可核的完整当日成员快照、一个冲突池记录。完整观察池指原当日收集范围内的成员齐全。回放中部分池还缺成员报价或连续日线，因此完整市场覆盖仍有限。

原项目持有者可从本地数据重建扩展的历史回放包，包含 `rows`、`pools`、已明确风险事件和各日历史候选。以下命令将自有研究记录输出至项目目录，原始数据及完整成员包仅写至公共仓库以外的本地目录。

```sh
python3 scripts/export_historical_replay.py \
  --archive ../a-share-phase-analyzer \
  --public-out data/historical-replay \
  --local-out ../a-share-phase-analyzer/output/leader/research/historical-replay-share-2026-12-17
env PYTHONPATH=src python3 -m a_share_leader \
  --input ../a-share-phase-analyzer/output/leader/research/historical-replay-share-2026-12-17/input.json \
  --json > data/cache/full-result.json
```

其他使用者如有自己的历史成员快照及日线使用权限，可用原 [数据准备流程](../../docs/data-preparation.md) 导入实际日期的完整名单与已核业务代码，生成 `--input` 所需的 JSON。若日期不存在快照，需要如实登记缺口。

## 验证结果

实际全量本地 `input.json` 已由 v0.3.0 成功读取和运行，覆盖43个信号日，逐日重算得到17条条件候选、6笔模拟买入。所有观察池同时满足完整性要求的日期为0，因此不能据此称为历史全市场完整复刻。固定历史推荐的实际发布时间口径以及显式历史时间代理口径均成功完成回放。2026-12-17 官方 BaoStock 单日下载实际返回5,222条有效沪深A股记录。详见 [validation.json](validation.json)。

真实行情及完整历史概念成员不包含在公开分支；这些文件留于本地回放包。GitHub 上上述自有研究归档可用于实际信号回测，数据下载与同日业务证据核验过程可复现。
