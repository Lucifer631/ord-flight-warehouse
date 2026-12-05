-- Run in the database selected by config.local.json.
GO
IF NOT EXISTS(SELECT 1 FROM sys.extended_properties
 WHERE class=0 AND name=N'FlightDW.project' AND CONVERT(nvarchar(200),value)=N'ORD-flight-warehouse-trial-v1')
 THROW 51009,'Select the project-owned flight warehouse',1;
GO
CREATE OR ALTER VIEW ads.pbi_ord_operations AS
WITH events AS (
 SELECT f.departure_date_key AS DateKey,f.airline_key AS AirlineKey,
        f.departure_hour AS Hour,N'离港' AS Direction,
        f.dep_delay_minutes AS DelayMinutes,f.is_cancelled,f.is_diverted,f.time_status
 FROM dwd.fact_flight f
 JOIN dwd.dim_airport a ON a.airport_key=f.origin_airport_key
 WHERE a.airport_code='ORD' AND f.departure_date_key BETWEEN 20250301 AND 20250331
 UNION ALL
 SELECT f.arrival_date_key,f.airline_key,f.arrival_hour,N'到港',
        f.arr_delay_minutes,f.is_cancelled,f.is_diverted,f.time_status
 FROM dwd.fact_flight f
 JOIN dwd.dim_airport a ON a.airport_key=f.dest_airport_key
 WHERE a.airport_code='ORD' AND f.arrival_date_key BETWEEN 20250301 AND 20250331
)
SELECT DateKey,AirlineKey,Hour,Direction,COUNT(*) AS FlightCount,
 SUM(CASE WHEN is_cancelled=0 AND is_diverted=0 AND DelayMinutes IS NOT NULL THEN 1 ELSE 0 END) AS DelaySampleCount,
 SUM(CASE WHEN is_cancelled=0 AND is_diverted=0 AND DelayMinutes>=15 THEN 1 ELSE 0 END) AS DelayedCount,
 SUM(CONVERT(bigint,CASE WHEN is_cancelled=0 AND is_diverted=0 THEN COALESCE(DelayMinutes,0) ELSE 0 END)) AS DelaySum,
 SUM(CONVERT(int,is_cancelled)) AS CancelledCount,
 SUM(CONVERT(int,is_diverted)) AS DivertedCount,
 SUM(CASE WHEN time_status='trusted' THEN 1 ELSE 0 END) AS TrustedCount
FROM events GROUP BY DateKey,AirlineKey,Hour,Direction;
GO
CREATE OR ALTER VIEW ads.pbi_ord_connections AS
SELECT CONCAT(t.prev_flight_key,'-',t.next_flight_key) AS PairID,
 n.departure_date_key AS DateKey,n.airline_key AS AirlineKey,n.departure_hour AS Hour,
 t.status AS Status,
 CASE t.status
 WHEN 'passed' THEN N'通过'
 WHEN 'airport_mismatch' THEN N'机场不连续'
 WHEN 'planned_time_inversion' THEN N'计划顺序冲突'
 WHEN 'actual_time_inversion' THEN N'实际时间冲突'
 WHEN 'gap_too_long' THEN N'过站超过24小时'
 WHEN 'intervening_abnormal_leg' THEN N'中间存在异常航段'
 WHEN 'unpositioned_blocker' THEN N'异常航段位置不明'
 WHEN 'departure_order_ambiguous' THEN N'排序不明确'
 ELSE N'其他排除' END AS StatusLabel,
 t.tail_number AS TailNumber,t.prev_origin AS PrevOrigin,t.prev_destination AS PrevDestination,
 t.next_origin AS NextOrigin,t.next_destination AS NextDestination,
 CONCAT(t.prev_airline,t.prev_flight_number) AS PrevFlight,
 CONCAT(t.next_airline,t.next_flight_number) AS NextFlight,
 CONCAT(t.prev_origin,N' → ',t.prev_destination) AS PrevRoute,
 CONCAT(t.next_origin,N' → ',t.next_destination) AS NextRoute,
 t.planned_turn_minutes AS PlannedTurn,t.actual_turn_minutes AS ActualTurn,
 t.turn_difference_minutes AS TurnDifference,
 t.prev_arr_delay_minutes AS PrevArrDelay,t.next_dep_delay_minutes AS NextDepDelay,
 p.scheduled_arrival_utc AS PrevScheduledArrivalUTC,
 p.actual_arrival_utc AS PrevActualArrivalUTC,
 n.scheduled_departure_utc AS NextScheduledDepartureUTC,
 n.actual_departure_utc AS NextActualDepartureUTC,
 t.prev_source_month AS PrevSourceMonth,t.prev_record_no AS PrevRecordNo,
 t.next_source_month AS NextSourceMonth,t.next_record_no AS NextRecordNo,
 t.prev_archive_path AS PrevArchive,t.prev_csv_member AS PrevMember,t.prev_source_sha256 AS PrevSHA256,
 t.next_archive_path AS NextArchive,t.next_csv_member AS NextMember,t.next_source_sha256 AS NextSHA256,
 pr.FlightDate AS PrevFlightDate,pr.CRSDepTime AS PrevCRSDepTime,pr.CRSArrTime AS PrevCRSArrTime,
 pr.DepTime AS PrevDepTime,pr.ArrTime AS PrevArrTime,pr.DepDelay AS PrevDepDelayRaw,pr.ArrDelay AS PrevArrDelayRaw,
 nr.FlightDate AS NextFlightDate,nr.CRSDepTime AS NextCRSDepTime,nr.CRSArrTime AS NextCRSArrTime,
 nr.DepTime AS NextDepTime,nr.ArrTime AS NextArrTime,nr.DepDelay AS NextDepDelayRaw,nr.ArrDelay AS NextArrDelayRaw,
 t.blocker_source_month AS BlockerSourceMonth,t.blocker_record_no AS BlockerRecordNo,
 t.blocker_is_cancelled AS BlockerIsCancelled,t.blocker_is_diverted AS BlockerIsDiverted,
 t.blocker_time_status AS BlockerTimeStatus,
 CONCAT(bl.reporting_code,b.flight_number) AS BlockerFlight,
 b.scheduled_departure_utc AS BlockerScheduledDepartureUTC,
 t.batch_id AS BatchID
FROM ads.connection_trace t
JOIN dwd.fact_flight p ON p.flight_key=t.prev_flight_key
JOIN dwd.fact_flight n ON n.flight_key=t.next_flight_key
JOIN ods.flight_raw pr ON pr.source_month=p.source_month AND pr.record_no=p.record_no
JOIN ods.flight_raw nr ON nr.source_month=n.source_month AND nr.record_no=n.record_no
LEFT JOIN dwd.fact_flight b ON b.flight_key=t.blocker_flight_key
LEFT JOIN dwd.dim_airline bl ON bl.airline_key=b.airline_key
WHERE t.owner_month='2025-03' AND (t.prev_destination='ORD' OR t.next_origin='ORD');
GO
CREATE OR ALTER VIEW ads.pbi_quality AS
SELECT service_date_key AS DateKey,airline_key AS AirlineKey,time_status AS Status,COUNT(*) AS RecordCount
FROM dwd.fact_flight WHERE source_month='2025-03'
GROUP BY service_date_key,airline_key,time_status;
GO
CREATE OR ALTER VIEW ads.pbi_calendar AS
SELECT date_key AS DateKey,full_date AS Date,day_number AS Day,weekday_number AS Weekday
FROM dwd.dim_date WHERE date_key BETWEEN 20250301 AND 20250331;
GO
CREATE OR ALTER VIEW ads.pbi_airlines AS
SELECT airline_key AS AirlineKey,reporting_code AS Code FROM dwd.dim_airline;
GO
CREATE OR ALTER VIEW ads.pbi_source_quality AS
SELECT SUM(RecordCount) AS SourceRows,
 SUM(CASE WHEN Status='trusted' THEN RecordCount ELSE 0 END) AS TrustedRows,
 SUM(CASE WHEN Status='inconsistent_reported_time' THEN RecordCount ELSE 0 END) AS TimeConflictRows
FROM ads.pbi_quality;
