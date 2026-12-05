# 航班数仓首月试跑

使用 BTS **Reporting Carrier On-Time Performance** 的 2025 年 3 月全国数据。先保留原始 ZIP，不解压、不改写。把 [BTS 官方 ZIP](https://transtats.bts.gov/PREZIP/On_Time_Reporting_Carrier_On_Time_Performance_1987_present_2025_3.zip) 保存为 `data/raw/bts_2025-03.zip`。

在本目录运行（Python 3.11 或更新版本，无需安装额外依赖）：

```powershell
python profile_bts.py data/raw/bts_2025-03.zip --month 2025-03 --output data/checks/bts_2025-03.json
```

检查记录包含源文件 SHA-256、每日行数、关键字段缺失数、时刻格式异常、午夜 2400、待验证业务键的重复数、ORD 进出港行数及到达延误阈值交叉核对。键重复只报告，不自动删行。

初筛按取消或备降、缺尾号、缺时间输入或机场、时刻格式异常的顺序归类，各类互斥。通过初筛只表示必要字段齐全且 HHMM 格式有效，尚未验证机场时区、UTC 时间或航段衔接。机场清单供下一步建立时区映射。

完整试跑读取 2025 年 2–4 月的全国数据，分析目标为 3 月。2 月和 4 月用于核验月界。建议使用独立的 Python 3.14 环境安装依赖，再从本目录执行。

```powershell
python -m pip install -r requirements.txt
.\run_trial.ps1 -Python python -Download
```

已有输入文件时直接运行 `.\run_trial.ps1 -Python python`。五个输入文件保存在 `data/raw`，其中三份是 BTS 原始压缩包，另两份是 OurAirports 和 OpenFlights 的机场参考。脚本记录每份源数据的 SHA-256。机场参考是可更新数据，精确重跑应复用同一批原始文件和时区库版本。

- `airport_timezones.py` 从机场坐标查询 IANA 时区，OpenFlights 用于交叉检查及处理历史机场代码。
- `normalize_utc.py` 根据计划出发当地日期和时刻定位起点，再用耗时和带符号延误推算四个 UTC 时间。推算结果回到机场当地时间校验，最大允许误差为 5 分钟。异常保留原因和可用的时间位置。
- `pair_flights.py` 对同一尾号按实际出发 UTC 排序，检查相邻记录。计划和实际过站均需大于 0 且不超过 24 小时。只要区间内出现同尾号的可见异常记录，就不建立候选衔接。通过及排除结果均保留原始月份和 CSV 数据记录序号，序号从表头之后第一条记录起计为 1。
- `data/checks` 存放机场时区、源文件检查、时间还原统计、候选衔接统计及案例。 `data/staging` 存放试跑生成的 Parquet 明细。

全国覆盖率以 3 月的前序航段计数，分母为尾号已知、排序明确且存在可见可信后序记录的前序航段。按月汇报衔接结果时以**后序航段的源文件月份**归属。涉及 ORD 的检查范围包括前序到达 ORD 或后序出发 ORD 的组合，因此也覆盖其中机场不一致的排除案例。
