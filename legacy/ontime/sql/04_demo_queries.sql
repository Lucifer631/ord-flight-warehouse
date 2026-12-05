-- 在 SSMS 连接本机 .，选择 Windows 身份验证，然后执行本文件。
-- Run in the database selected by config.local.json.
GO

-- 1. 四层表的记录数。
SELECT s.name AS layer_name,t.name AS table_name,SUM(p.rows) AS row_count
FROM sys.tables t JOIN sys.schemas s ON s.schema_id=t.schema_id
JOIN sys.partitions p ON p.object_id=t.object_id AND p.index_id IN(0,1)
WHERE s.name IN('ods','dwd','dws')
GROUP BY s.name,t.name ORDER BY s.name,t.name;

-- 2. ORD 按机场当地计划日期统计。率值应重新汇总分子和分母。
SELECT full_date,airport_role,SUM(flight_count) AS flights,
 SUM(cancelled_count) AS cancelled,
 CAST(1.0*SUM(arrival_delayed_count)/NULLIF(SUM(arrival_delay_sample_count),0) AS decimal(10,4)) AS arrival_delay_rate,
 CASE WHEN SUM(arrival_delay_sample_count)>=30 THEN CAST(1.0*SUM(arrival_delay_sum)/SUM(arrival_delay_sample_count) AS decimal(12,2)) END AS mean_arrival_delay_minutes
FROM ads.ord_operations
WHERE full_date>='20250301' AND full_date<'20250401'
GROUP BY full_date,airport_role ORDER BY full_date,airport_role;

-- 3. ORD 航司和计划时段分布。
SELECT reporting_code,airport_role,scheduled_hour,SUM(flight_count) AS flights,
 SUM(arrival_delay_sample_count) AS effective_samples,
 CAST(1.0*SUM(arrival_delayed_count)/NULLIF(SUM(arrival_delay_sample_count),0) AS decimal(10,4)) AS arrival_delay_rate
FROM ads.ord_operations
WHERE full_date>='20250301' AND full_date<'20250401'
GROUP BY reporting_code,airport_role,scheduled_hour
ORDER BY reporting_code,airport_role,scheduled_hour;

-- 4. 后序出发地为 ORD 的候选衔接及通过样本的过站偏差。
SELECT reporting_code,scheduled_hour,SUM(candidate_count) AS candidates,
 SUM(passed_count) AS passed,SUM(excluded_count) AS excluded,
 CASE WHEN SUM(passed_count)>=30 THEN CAST(1.0*SUM(turn_difference_sum)/SUM(passed_count) AS decimal(12,2)) END AS mean_turn_difference_minutes
FROM ads.ord_connections WHERE owner_month='2025-03'
GROUP BY reporting_code,scheduled_hour
ORDER BY reporting_code,scheduled_hour;

-- 5. 真实通过案例。实际过站 450 分钟，计划过站 444 分钟。
SELECT * FROM ads.connection_trace
WHERE prev_source_month='2025-03' AND prev_record_no=478800
  AND next_source_month='2025-03' AND next_record_no=477794;

-- 6. 真实断链案例及中间取消航段。
SELECT * FROM ads.connection_trace
WHERE prev_source_month='2025-03' AND prev_record_no=440161
  AND next_source_month='2025-03' AND next_record_no=434236;
SELECT * FROM ads.flight_trace
WHERE source_month='2025-03' AND record_no IN(440161,436654,434236);

-- 7. 跨月、跨日期变更线的候选衔接。
SELECT * FROM ads.connection_trace
WHERE prev_source_month='2025-04' AND next_source_month='2025-03' AND status='passed';

-- 8. 批次日志。重跑会增加批次，业务记录数保持一致。
SELECT * FROM ods.load_batch ORDER BY batch_id;

-- 9. 3 月时间不可信的记录，保留原始字段和源文件信息。
SELECT * FROM ads.flight_trace
WHERE source_month='2025-03' AND time_status='inconsistent_reported_time';
