CREATE OR ALTER VIEW ads.ord_v3_operations_source AS
WITH events AS (
 SELECT f.departure_date_key AS DateKey,f.airline_key AS AirlineKey,
        f.departure_hour AS Hour,N'离港' AS Direction,
        f.dep_delay_minutes AS DelayMinutes,f.is_cancelled,f.is_diverted,f.time_status
 FROM dwd.fact_flight f
 JOIN dwd.dim_airport a ON a.airport_key=f.origin_airport_key
 WHERE a.airport_code='ORD'
 UNION ALL
 SELECT f.arrival_date_key,f.airline_key,f.arrival_hour,N'到港',
        f.arr_delay_minutes,f.is_cancelled,f.is_diverted,f.time_status
 FROM dwd.fact_flight f
 JOIN dwd.dim_airport a ON a.airport_key=f.dest_airport_key
 WHERE a.airport_code='ORD'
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
CREATE OR ALTER VIEW ads.pbi_t100_v2_routes_source AS SELECT * FROM ads.t100_ord_capacity;
GO
IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID('dws.ord_v3_operations') AND name='IX_collab_operations_date')
CREATE INDEX IX_collab_operations_date ON dws.ord_v3_operations(DateKey);
GO
IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID('dws.ord_v3_connections') AND name='IX_collab_trace_month')
CREATE INDEX IX_collab_trace_month ON dws.ord_v3_connections(NextSourceMonth);
GO
IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID('dws.t100_v2_report_routes') AND name='UX_collab_route_grain')
CREATE UNIQUE INDEX UX_collab_route_grain ON dws.t100_v2_report_routes(MonthKey,CarrierKey,OriginID,DestID,Direction);
