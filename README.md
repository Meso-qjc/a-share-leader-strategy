# A 股龙头策略 · 离线研究版

[查看龙头策略公开模拟看板](https://leader-strategy-desk.vercel.app) · 收盘复盘、模拟持仓、历史交易、收益曲线和策略研究。

[策略研究迭代日志](docs/research-log.md) · 每轮规则试验、回测对比及采用状态；正式模型按明确批准的版本发布。

## 版本与研究分支

`main` 为稳定主分支，当前稳定策略为 **v0.4.0**，2026年12月21日经用户确认。上一稳定模型v0.3.0见 [16357ba](https://github.com/Meso-qjc/a-share-leader-strategy/commit/16357ba81c2b9b46511de96c38b52822618ed361)。后续试验在独立的 `research/<主题>` 分支中开发、回测并更新该分支的研究日志。用户审核 Pull Request 并明确同意后，才合并及发布下一稳定版本。

[查看研究分支](https://github.com/Meso-qjc/a-share-leader-strategy/branches) · [分支维护约定](AGENTS.md)

用逐日行情、当时的题材成员和人工核实的业务关联，复现收盘选股、下一交易日开盘模拟成交、五仓综合风险预算与退出。每笔交易都能追溯到信号日、成交价、数量和费用。支持 Python 3.11 及以上，仅依赖标准库。

**先试跑一次。** 在仓库根目录执行以下命令，无需行情账号、联网或安装依赖。

```sh
env PYTHONPATH=src python3 -m a_share_leader
```

第四版虚构示例买入3只，按初始ATR止损退出其中1只，末日总资产应为100,187.58元。旧版两仓示例可加 `--exit-mode ma17` 复现86,078元的历史测试结果。示例只检验交易流程。

## 下载回放输入及数据脚本

- [直接运行的示例 JSON](examples/replay-input.json)，含逐日行情与题材快照，全部为虚构测试数据。
- [真实行情下载和回放输入构建脚本](scripts/prepare_replay_input.py)及[使用说明](docs/data-preparation.md)。可从本地数据源生成真实回放 JSON，并逐日增量更新。
- [业务关联及风险核验文件结构](examples/review-checks.json)与[真实业务核验记录样例](examples/verified-business-2026-12.json)。按当时已查证资料填写。


```sh
env PYTHONPATH=src python3 -m a_share_leader --example > sample.json
env PYTHONPATH=src python3 -m a_share_leader --input sample.json --json > result.json
env PYTHONPATH=src python3 -m unittest discover -s tests
```

也可在虚拟环境中执行 `python3 -m pip install .`，之后直接运行 `a-share-leader`。仓库提供独立运行的[数据准备脚本和每日更新指南](docs/data-preparation.md)，可使用 BaoStock 下载真实日线、采集当日概念快照或导入已有研究档案。[输入格式和示例逐笔解读](examples/README.md)说明如何准备交易日、日线、题材快照、风险事件和成本。

```python
import json
from pathlib import Path
from a_share_leader import run

data = json.loads(Path("sample.json").read_text(encoding="utf-8"))
account = run(**data)
for fill in account["execution_log"]:
    print(fill["date"], fill["code"], fill["action"], fill["reason"])
print(account["total_assets"], account["portfolio_return_pct"])
```

## 收盘后怎样选股

1. 使用沪深人民币 A 股，剔除北交所、B 股、ST 和退市标记股票。按当日有效成员算题材广度。每个有效成员至少需要 41 根完成日线。成员数不符、重复、缺失行情或缺少历史时，不用该池确认候选。
2. 题材至少一半上涨，严重负反馈严格低于 10%。严重负反馈指跌幅达到本组涨跌幅限制的一半。池内强势成员至少三只，标的之外至少两只具备已核实的同题材业务。10% 组涨幅至少 3%，20% 组至少 6%。全市场上涨比例不作为开关。
3. 同题材同制度组依次比较连板数、20 日涨幅和按制度上限归一化的日涨幅。只考虑当组第一或本次回放此前已及时入选且发生回踩的标的。要求收盘不低于 MA10、MA5 不低于 MA10、MA10 高于三个交易日前。
4. [入场组合](src/a_share_leader/leader_entry_rules.py)限于连续两板以上叠加连续放量或震荡收复、双阳结构叠加上涨趋势、近 20 日内有两板以上且在支撑附近回踩收复或出现双阳。单独震荡收复不够。当日一字涨停、近三日多次一字、无充分证据的缩量连板或已确认重大风险均排除。形态的窗口和量价阈值见[参数实现](src/a_share_leader/leader_patterns.py)。
5. 先按组合优先级，再按 20% 组优先、连板高度与 20 日收益排序。跨池同股去重，等序时沿用输入中首个合格题材。每日最多两只，允许空名单。用 `decisions` 中的 `coverage_complete` 区分缺资料和完整扫描无候选。

## 怎样模拟持仓｜第四版

初始10万元，共享现金、最多同时5只，单笔目标预算取前一完成收盘总资产的10%–50%，开仓时预留20%现金。买入按候选排序、下一交易日正常开盘价代理及合法股数进行；同开盘卖出款不用于新买入。已确认风险优先，不重复加仓。

### 综合风险权重

- H = 题材上涨比例超50%归一化与对象之外强势成员密度（30%满分锚点）的均值。
- E = 信号日及此前20段收盘价格净上涨除以绝对变化之和，限制0–1。
- V = 最近5个完整交易日收盘价×成交量均值除以前20日同口径均值再除以2，限制0–1。
- D = max(2×ATR14 / 信号日收盘价，收盘高于MA17的正距离比例)。ATR14为14个有效完成日真实波幅的简单均值。
- 目标预算比例 = min(0.10 + 0.40 × (H+E+V)/3, clip(0.02/D, 0.10, 0.50))。2%是理论风险预算，10%下限、跳空和流动性使实际损失可能超过该比例。缺必要因子时跳过模拟买入并记录原因。

| 完成收盘或已确认风险条件 | 执行 |
|---|---|
| 收盘严格超过模拟买入成交价30% | 下一正常可卖日开盘全仓止盈，恰好30%不触发 |
| 收盘低于或等于买入风险基准×(1−2×信号日ATR14/收盘) | 下一正常可卖日开盘全仓止损 |
| 连续两个有效完成收盘低于MA17 | 下一正常可卖日开盘全退 |
| 已核实重大风险、证券特殊状态 | 按可交易性退出，特殊制度或权益数据不足时报告缺口 |

新持仓不设分批。旧模式用 `--exit-mode ma17` 复现原两仓两次卖出及题材尾仓规则。默认单边滑点0.1%，佣金0.03%且最低5元、过户费0.001%，卖出印花税0.05%，均为研究费用假设。日线开盘不能证明实际流动性或排队成交。

实际时点和锁量检验：

```sh
env PYTHONPATH=src python3 -m a_share_leader --input your.json --require-actual-publication --json
env PYTHONPATH=src python3 -m a_share_leader --input your.json --require-actual-publication --locked-quantity --json
```

无实际发布时间的输入默认按日线假设回放，显式开启实际时点选项时跳过此类买入。用户正式复盘使用实际时点口径。第四版以12月21日收盘为生效点，原本地模拟账户的现金、持仓及成交记录连续衔接；公开独立回放按给定区间从初始资金起算。

**选择证据。** 统一到2026年12月18日完成收盘，67套既有符合预算约束的配方中按可核实际发布时间及次日正常开盘模拟净收益排名第一：第四版-1.00%、平仓3胜/10、最大回撤-6.67%；宽松时间口径+0.64%、事前锁量-0.79%、历史行业代理-26.43%。旧累计模拟+29.88%含早期时间代理与历史规则，不归属于第四版。均为已观察历史，尚未获得稳定正收益或真正独立样本验证。详见[第四版选择研究](docs/v4-selection.md)。

## 研究选项 · 持有至收盘涨幅严格超过30%

以参数 `--exit-mode hold30` 启用独立回测方案。取消普通价格止损、MA17退出、题材尾仓退出及分批止盈。每个完成收盘相对模拟买入成交价严格超过 30% 后，下一可卖开盘一次清仓，包括已经涨停的收盘。确认重大风险与特殊证券状态仍按原规则处理。真实成交受开盘跳空、涨跌停、费用及滑点影响。未达到目标的余仓按期末收盘估值，可能长期占用资金。

```sh
env PYTHONPATH=src python3 -m a_share_leader --input examples/replay-input.json --exit-mode hold30 --json
```

Python API 亦可传入 `run(..., exit_mode="hold30")`。默认 `v4` 执行第四版规则；`ma17` 显式启用第三版。分别统计已平仓胜率及未平仓损益，避免仅观察达到止盈目标的交易。该选项用于独立研究。

## 复核结果与边界

- `metrics` 按整笔全部退出后的含费净损益统计胜率，未平仓时胜率为空。最大回撤按初始资金与逐日收盘总资产的历史高点计算，以非正百分数表示。
- `decisions` 保留题材统计、前排、筛选依据与候选。`unfilled_recommendations` 记录未成交原因。
- `execution_log`、`open_positions`、`closed_positions`、`equity` 分别给出逐笔记录、持仓、平仓与资产曲线。`post_sale_followup` 仅作卖出后的观察，不参与交易判断。
- 使用者须提供真实交易日序列、历史完整成员、当时可见的业务证据与风险事件。软件无法从输入中发现整个市场漏掉的交易日，也无法独立核实人工标注。建议保留带时区的发布时间。交易日列表结束时，末日信号不会产生未来成交。
- 仅模拟常规 10% 和 20% 制度。新股无限价期、特殊涨跌幅、权益分派和其他例外需要额外核实。持仓期间遇到未核对的除权衔接会暂停核算。没有打包真实账户、历史推荐、行情数据或第三方文章。

本项目用于研究及复现。请独立验证数据与假设，历史模拟不能保证未来表现。

## 许可

[MIT](LICENSE) 适用于本仓库中的代码及配套文档。使用外部数据时须自行确认相应权限。
