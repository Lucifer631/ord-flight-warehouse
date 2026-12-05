# 航班数仓 SQL Server 入库

本阶段在本机 SQL Server 建立独立数据库 FlightDW_ORD，将 2025 年 2–4 月的首月试跑结果转换为可查询的数仓。候选衔接计算窗口为 3 月，保留与相邻月份有关的边界组合。

## 查询

在 SQL Server Management Studio 中连接服务器 `.`，选择 Windows 身份验证，打开 `sql/04_demo_queries.sql`。该文件提供四层记录数、ORD 日期和时段汇总、衔接过站、原始记录追溯及批次日志查询。

Power BI 的 SQL Server 数据源可使用服务器 `.` 和数据库 `FlightDW_ORD`。汇总入口为 `ads.ord_operations` 和 `ads.ord_connections`，追溯入口为 `ads.connection_trace` 和 `ads.flight_trace`。

## 重跑

本机已有所需 Python 和 ODBC 驱动。在本文件夹的 PowerShell 中执行下面的命令。

```powershell
& 'F:\anaconda3\python.exe' .\load_warehouse.py
```

已经完整装载且输入快照未变化时，可以只重跑 3 月航段，同时刷新整个 3 月计算窗口的衔接与汇总。

```powershell
& 'F:\anaconda3\python.exe' .\load_warehouse.py --month 2025-03
```

选择月份的重跑会沿用已经验证的相邻月份航段。输入文件或处理结果变化时，先执行完整装载，以同步跨月上下文。

输入默认读取相邻文件夹 `..\航班数仓首月试跑`。如需指定输入位置，可添加 `--source '输入文件夹绝对路径'`。在其他电脑使用时，先安装 Microsoft ODBC Driver 18 和 requirements.txt 中的 Python 依赖，再通过 `--server` 指定 SQL Server。

## 物理模型

| 层 | 表或视图 | 一行的含义 |
|---|---|---|
| ODS | source_file | 一份有 SHA-256 的 BTS 原始压缩包 |
| ODS | flight_raw | 一条航段的核心原始字段及源文件记录位置 |
| ODS | connection_result | 计算窗口内的一组相邻航段及全部失败标记 |
| ODS | load_batch | 一次装载，包含输入指纹、开始结束时间及状态 |
| DWD | dim_date | 一个当地日期 |
| DWD | dim_airport | 一个 BTS 机场标识及机场时区参考 |
| DWD | dim_airline | 一个 DOT 承运人标识及申报代码 |
| DWD | fact_flight | 一条有稳定业务键和代理键的航段 |
| DWD | fact_connection | 一组前后航段关系，包含通过或排除结果 |
| DWS | flight_daily | 当地计划日期、航司、机场角色和计划小时的航班汇总 |
| DWS | connection_daily | 后序当地计划日期、航司、出发机场、小时及归属月份的衔接汇总 |
| ADS | airport_operations、ord_operations | 机场运行与 ORD 运行汇总 |
| ADS | connection_analysis、ord_connections | 以后序出发机场为衔接点的分析 |
| ADS | flight_trace、connection_trace | 从事实查回 ODS 原始字段和 ZIP 内记录位置 |

完整原始字段保存在输入文件夹的 BTS ZIP 中。ODS 保留 20 个核心源字段。 `record_no` 为 CSV 表头后的数据记录序号，从 1 开始。SQL 的 UTC 列使用 datetime2(0)，列名明确标示 UTC。

航段业务键由航班日期、DOT 承运人、航班号、出发机场 ID、到达机场 ID 和计划出发时刻组成，经过唯一性检查后计算 SHA-256。代理键按业务键复用，源文件重新排序时不会单凭行号重建航段身份。

## 指标口径

出发视角使用出发机场的当地计划日期和小时，到达视角使用到达机场的当地计划日期和小时。 `2400` 换算为次日 00:00。取消航班也尽可能恢复独立可核验的计划到达日期，无法确认到达日期的记录保留在事实表，并在核对结果中计数。

到达延误率以非取消、非备降且 ArrDelay 有效的航段为分母，ArrDelay 大于等于 15 分钟为延误。平均到达延误保留提前到达的负数。取消率以对应视角的计划航段为分母。多个汇总组组合时，应重新汇总分子与分母，不能平均各组比率。

平均到达延误和平均过站指标使用 30 个有效样本的初始展示门槛。细粒度 ADS 行未达到门槛时，平均值返回 NULL，底层样本数与度量和仍保留，供更高层级重新汇总后判断是否展示。

衔接按后序航段的源月份归属，ORD 衔接汇总的机场角色为后序出发机场。试跑报告中“涉及 ORD”的排除统计还包含前序到达 ORD、后序从其他机场出发的组合，可在追溯视图查询。衔接过站均值只计算通过规则的组合。

## 发布与验证

装载先读取暂存表，在读取时逐条对照 BTS ZIP 中的原始字段。暂存完成后，ODS、DWD 和 DWS 在同一事务中发布。发布失败会回滚，批次状态记录为 failed。装载使用数据库应用锁防止两个装载任务同时发布。

同一输入快照重跑时，系统对比航段代理键 SHA-256、DWS 全量有序行 SHA-256、月度行数和度量汇总。源文件、处理明细或时区映射发生变化时按新快照发布，并重新执行行数、维度关联、候选衔接及汇总对账。

下面的验证命令会完整重跑一次，再在全部发布语句执行完、提交之前主动抛出错误，检查事务回滚及批次失败日志。日志中的 `INTENTIONAL_ROLLBACK_CHECK` 表示这项主动验证。

```powershell
& 'F:\anaconda3\python.exe' .\verify_reload.py
```

该验证会产生一条成功重跑批次和一条主动失败批次。 `results/reload_and_rollback.json` 记录完整对比结果。

该装载器当前固定接收 2–4 月航段和 3 月衔接窗口。运行结果及验证记录位于 results 文件夹。
