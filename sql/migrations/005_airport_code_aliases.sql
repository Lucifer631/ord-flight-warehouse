CREATE TABLE dwd.ord_airport_code_alias (
    bts_airport_id int NOT NULL,
    canonical_code varchar(8) NOT NULL,
    source_code varchar(8) NOT NULL,
    first_source_month char(7) NOT NULL,
    reference_url nvarchar(400) NOT NULL,
    CONSTRAINT PK_ord_airport_code_alias PRIMARY KEY (bts_airport_id, source_code),
    CONSTRAINT CK_ord_airport_code_alias_distinct CHECK (canonical_code <> source_code)
);

-- BTS assigns DJT throughout its August 2026 source files for the former PBI.
INSERT dwd.ord_airport_code_alias VALUES (
    14027, 'PBI', 'DJT', '2026-08',
    N'https://www.pbia.org/articles/post/president-donald-j-trump-international-airport-name-change-takes-effect/'
);
GO

CREATE OR ALTER VIEW ads.ord_v3_connections_source AS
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
 t.tail_number AS TailNumber,
 CONVERT(varchar(8),pr.Origin) AS PrevOrigin,CONVERT(varchar(8),pr.Dest) AS PrevDestination,
 CONVERT(varchar(8),nr.Origin) AS NextOrigin,CONVERT(varchar(8),nr.Dest) AS NextDestination,
 CONCAT(t.prev_airline,t.prev_flight_number) AS PrevFlight,
 CONCAT(t.next_airline,t.next_flight_number) AS NextFlight,
 CONCAT(CONVERT(varchar(8),pr.Origin),N' → ',CONVERT(varchar(8),pr.Dest)) AS PrevRoute,
 CONCAT(CONVERT(varchar(8),nr.Origin),N' → ',CONVERT(varchar(8),nr.Dest)) AS NextRoute,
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
FROM ads.ord_v3_connection_trace t
JOIN dwd.fact_flight p ON p.flight_key=t.prev_flight_key
JOIN dwd.fact_flight n ON n.flight_key=t.next_flight_key
JOIN ods.flight_raw pr ON pr.source_month=p.source_month AND pr.record_no=p.record_no
JOIN ods.flight_raw nr ON nr.source_month=n.source_month AND nr.record_no=n.record_no
LEFT JOIN dwd.fact_flight b ON b.flight_key=t.blocker_flight_key
LEFT JOIN dwd.dim_airline bl ON bl.airline_key=b.airline_key
WHERE (t.prev_destination='ORD' OR t.next_origin='ORD');
