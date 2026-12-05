# ORD 航班数仓协作开发

本项目是已有航班数仓的协作开发版本。使用 SQL Server 2019 或兼容版本、Python 3.11 以上和 ODBC Driver 18。本机已用 Python 3.13.5、SQL Server 2019 Developer 验证，默认数据库为 `FlightDW_ORD_Dev`。

## 下载和参与

- **查看成品**。从 [Releases](https://github.com/Lucifer631/ord-flight-warehouse/releases/latest) 下载 `ORD-Power-BI-2026-08.pbix`。报表已导入 2025 年 1 月至 2026 年 8 月数据，用 Power BI Desktop 打开即可查看。`ORD-User-Manual.docx` 是使用说明书，`ORD-Workbench-Demo.webm` 展示网页的查证、认领和结案流程。
- **在本机跑工作台**。从 [Releases](https://github.com/Lucifer631/ord-flight-warehouse/releases/latest) 下载 `ORD-Input-Data-20-Months.zip`，解压到代码根目录，再按[从零重建本机数仓](docs/从零重建.md)操作。网页运行在自己电脑的 `http://127.0.0.1:8765/`。
- **继续开发**。使用 `git clone https://github.com/Lucifer631/ord-flight-warehouse.git` 获取代码。公开仓库允许下载和 Fork，组员可以用 Fork 提交 Pull Request。直接推送由仓库所有者添加 Collaborator 后开放。

## ORD 衔接复盘工作台

已发布 2025 年 1 月至 2026 年 8 月的 20 个月数据。Power BI 提供运行、衔接和运力分析。工作台提供单航班待办、专项复盘、原始 CSV 核查、认领和结案记录。工作台面向单机课堂演示，处理人姓名用于记录操作人。

```powershell
.\run.ps1 -Task migrate
.\run.ps1 -Task review-replay
.\run.ps1 -Task review
```

浏览器打开 `http://127.0.0.1:8765/`。已有报表月份第一次升级时运行 `review-replay`。以后正常通过 `refresh` 发布报表时，工单随发布一并生成。演示可选 2026-08-23 的 **AA2343 → AA1461**，或 2026 年 8 月 UA 的 ORD → BOS 午间专项。

规则使用后序航班在 ORD 的当地计划出发日。单航班需要后序出发延误和过站偏差均至少 30 分钟，每个运营日按偏差、后序延误和衔接编号排序，前 10 项标为优先。专项按月、后序航司、出港目的地和四小时计划时段归并，当前规则需要至少 50 组有效衔接、5 组命中、4 个命中运营日，且命中率至少 15%。规则版本和值可在 `app.review_rule` 查询。调整阈值时新增规则版本并切换活动版本，历史工单继续保留。

期末交付版本把工单、处理事件和专项成员写入 `app`，并通过 `ads.ord_review_monthly` 提供状态统计。活动版本相同、对象相同的工单幂等生成。认领和结案有独立事件，重跑保留已认领的证据快照和结案结论。

```powershell
.\.venv\Scripts\python.exe tests/verify_review_workbench.py
.\.venv\Scripts\python.exe scripts/evaluate_reviews.py --month 2026-08
```

工作台验收使用事务回滚清理测试操作。对照脚本将排序对照、盲评空表及分组键写入 `results`。

## 同学第一次接手

1. 获取源码和 Releases 的输入数据包，解压后保留 `data/ontime`、`data/t100` 目录。
2. 按[从零重建本机数仓](docs/从零重建.md)创建数据库、入库、发布并启动工作台。已有组内开发库备份的同学可依照文档中的还原路径接手。
3. 执行 `python scripts/configure_powerbi.py`，然后打开 `powerbi/ORD航班运行.pbip`，在 Power BI 中刷新。配置同步修改 SQL 数据源分区，请留在本机。

下文的 `python` 应使用同一个安装过依赖的环境。可以直接使用 `.venv\Scripts\python`。

## 当前改进

- 查询索引：针对 ORD 到港、离港、尾号追溯、衔接月份和状态筛选建立索引。原有索引保留，提供回退脚本。索引构建限制并行度，避免占满本机工作线程。
- 日汇总：原核心加载器按本次输入影响的“旧当地日期和新当地日期”更新日汇总；跨月、2400 次日日期和原有分组消失均纳入删除范围。
- 报表准备表：运行总览、衔接追溯、来源质量、T100 航线运力支持指定月份原子发布；其他月份保持不变。
- T100：复用已有单月原始数据入库流程，新增统一配置入口，完成后只刷新该月报表准备表。
- 协作：统一目录、独立本机配置、编号 SQL 变更及校验和、回退脚本、单元测试和 GitHub 检查。

## 日常命令

```powershell
# 五类典型查询：预热一次，重复三次，保留结果指纹和统计信息
python scripts/benchmark.py before
python scripts/migrate.py
python scripts/benchmark.py after

# 已加载事实表到报表准备表：只重建选中月份
python scripts/refresh_month.py --month 2025-03
python scripts/refresh_month.py --month 2025-02 2025-03 2025-04

# T100 单月原始数据已放在配置目录：原始入库后按月发布
python scripts/load_t100_month.py --month 2025-04

# 航班事实或异常上下文有变化时，完整上下文重算衔接
python scripts/rebuild_connections.py
# 完成衔接重算后，刷新所有已加载月份的衔接报表
python scripts/refresh_month.py --month 2025-02 2025-03 2025-04

# 验证
python -m unittest discover -s tests -p "test_*.py" -v
python tests/verify_month_refresh.py
python tests/verify_daily_boundaries.py
```

## 范围与更新顺序

### 接入新的准点月份

将 BTS 官方全国 ZIP 保存为 `data/ontime/data/raw/bts_YYYY-MM.zip`。使用 `source_pipeline/profile_bts.py` 生成当月检查报告，将结果与各已加载月份的报告一起交给 `airport_timezones.py`，然后用该映射运行 `normalize_utc.py`。按现有命名保存当月的 `legs_YYYY-MM.parquet` 和检查报告。新月份可用下面的命令追加，`--mapping` 指向此次清洗使用的机场时区文件：

```powershell
python scripts/load_ontime_month.py --month 2025-05 --mapping data/ontime/data/checks/airport_timezones_2025-05.json
```

追加前会校验原始文件摘要，暂存时逐行核对 CSV。相同快照重复运行会直接返回。如果同一个月份已从不同快照加载，需要先决定旧数据的修订方式。追加入口只更新航段与受影响的日汇总，现有报表使用的衔接结果在下一步统一重算。

在 `config.local.json` 的 `months` 中列出全部已加载准点月份，并保持升序。运行 `scripts/rebuild_connections.py`，加载新月 T-100，再对已入库的月份执行 `scripts/refresh_month.py`。增加准点月份可能改变旧月衔接，重算后需把所有受影响月份一起发布。Power BI 的运行月份与 T-100 比较月份自动读取已发布月份，发布后在 Desktop 中刷新源工程。

T-100 的官方下载入口为 `legacy/t100/tools/download_t100.py --year 2025 --month 5`。首次运行先建立 `data/t100/results`，并保留一起下载的 ZIP 与 `.manifest.json`。从另一台电脑的备份还原后，可运行 `scripts/relink_source_archives.py` 将库中的来源路径指向本机上哈希一致的原始文件。

`refresh_month.py` 从已入库的事实和汇总生成报表准备表，不下载数据，也不会自动重算尾号衔接。它是按月发布入口，不是原始航班端到端增量采集器。

前三个月的核心航班加载器仍要求同一份已成功加载的输入快照才允许选择月份重试；这条保护继续保留。改变准点原始输入时，应先通过 `legacy/ontime/load_warehouse.py` 的完整加载和校验，再完整上下文重算衔接。核心加载器的日汇总已改为局部更新，但原有三月衔接窗口和三个月验收范围尚未泛化到任意新月份。

准点原始处理入口为 `source_pipeline/run_trial.ps1`，它默认从本机配置读取输出数据目录，也可通过 `-DataRoot` 指定。调用时通过 `-Python` 指定项目虚拟环境的解释器。

衔接计算不能只凭“相邻月份”猜依赖：时间位置未知的异常航段可能阻断同尾号更远的组合。因此 `rebuild_connections.py` 读取配置中所有已加载月份的上下文，按差异更新记录，保留未变化组合及其批次。输入 Parquet 必须与 SQL 中的航班事实来自同一批处理结果；行数检查只是防误用，不代替来源快照验证。

T100 入库与报表发布是两个独立事务；如果发布失败，已成功入库的数据仍保留，修复问题后单独重试 `refresh_month.py`。如果航班与 T100 都有变化，先更新两种来源，再重算衔接并刷新全部受影响报表。

初始交接版验证范围为 2025 年 2—4 月。旧核心入库入口仍用于原始试跑的重放，新月份走独立追加入口。每个新增月份应核对源文件行数、月界衔接、报表日期与原始记录追溯。

## 目录

| 目录 | 内容 |
|---|---|
| `scripts` | 当前统一入口、配置、性能测试、迁移、衔接重算与按月发布 |
| `sql/migrations` | 按编号执行、执行后不可修改的数据库变更 |
| `sql/rollback` | 索引回退脚本和回退说明 |
| `legacy/ontime` | 核心航班原始入库，已适配配置并改进日汇总更新 |
| `legacy/t100/tools` | T100 单月入库和官方下载模块 |
| `legacy/connections` | 原衔接算法参考，勿直接运行旧扩展入口 |
| `source_pipeline` | 原始准点数据检查、时区和 UTC 还原程序 |
| `powerbi` | 可在 Git 中管理的 PBIP 报表和语义模型 |
| `tests` | 本地单元测试与开发库集成验收 |
| `docs` | 协作约定、交接及性能验收说明 |
| `results` | 本机检查结果，不提交 Git |
| `handoff` | 数据库备份及数据交接包，不提交 Git |

详细分工和提交约定见 `docs/协作约定.md`，实测证据见 `docs/优化验收.md`。
