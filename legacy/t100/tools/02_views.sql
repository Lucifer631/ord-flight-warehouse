CREATE OR ALTER VIEW ads.t100_ord_capacity AS
WITH passenger_routes AS (
 SELECT month_key,carrier_key,origin_airport_key,dest_airport_key,
  SUM(source_row_count) AS SourceRowCount,SUM(valid_route_row_count) AS ValidRowCount,
  SUM(departures_scheduled) AS ScheduledDepartures,SUM(departures_performed) AS PerformedDepartures,
  SUM(seats) AS Seats,SUM(passengers) AS Passengers,
  SUM(available_seat_miles) AS AvailableSeatMiles,SUM(revenue_passenger_miles) AS RevenuePassengerMiles
 FROM dws.t100_route_monthly WHERE service_class='F' AND aircraft_config IN(1,3)
 GROUP BY month_key,carrier_key,origin_airport_key,dest_airport_key
), scoped AS (
 SELECT r.*,N'离港' AS Direction,d.airport_code AS OtherAirport
 FROM passenger_routes r
 JOIN dwd.dim_t100_airport o ON o.airport_key=r.origin_airport_key
 JOIN dwd.dim_t100_airport d ON d.airport_key=r.dest_airport_key
 WHERE o.airport_code='ORD' AND o.airport_key<>d.airport_key AND r.ValidRowCount>0
 UNION ALL
 SELECT r.*,N'到港',o.airport_code
 FROM passenger_routes r
 JOIN dwd.dim_t100_airport o ON o.airport_key=r.origin_airport_key
 JOIN dwd.dim_t100_airport d ON d.airport_key=r.dest_airport_key
 WHERE d.airport_code='ORD' AND o.airport_key<>d.airport_key AND r.ValidRowCount>0
)
SELECT s.month_key AS MonthKey,s.carrier_key AS CarrierKey,c.unique_code AS CarrierCode,c.carrier_name AS CarrierName,
 s.origin_airport_key AS OriginID,s.dest_airport_key AS DestID,o.airport_code AS Origin,d.airport_code AS Dest,
 CONCAT(o.airport_code,N' → ',d.airport_code) AS Route,
 CONCAT(s.origin_airport_key,'-',s.dest_airport_key) AS RouteID,
 s.Direction,s.OtherAirport,s.SourceRowCount,s.ValidRowCount,
 s.ScheduledDepartures,s.PerformedDepartures,s.Seats,s.Passengers,s.AvailableSeatMiles,s.RevenuePassengerMiles,
 t.source_flight_count AS OnTimeRecords,t.noncancelled_count AS OnTimeNoncancelled,
 CASE WHEN t.month_key IS NULL THEN NULL ELSE s.PerformedDepartures-t.noncancelled_count END AS DepartureDifference,
 CASE WHEN t.month_key IS NULL THEN N'仅T-100有记录' ELSE N'双方有记录' END AS Coverage,
 c.shared_airline_key AS SharedAirlineKey
FROM scoped s
JOIN dwd.dim_t100_carrier c ON c.carrier_key=s.carrier_key
JOIN dwd.dim_t100_airport o ON o.airport_key=s.origin_airport_key
JOIN dwd.dim_t100_airport d ON d.airport_key=s.dest_airport_key
LEFT JOIN dws.t100_ontime_route_monthly t ON t.month_key=s.month_key AND t.dot_id=s.carrier_key
 AND t.origin_bts_airport_id=s.origin_airport_key AND t.dest_bts_airport_id=s.dest_airport_key;
GO
CREATE OR ALTER VIEW ads.t100_ord_reconciliation AS
WITH t AS (
 SELECT MonthKey,CarrierKey,OriginID,DestID,SUM(PerformedDepartures) AS T100Performed,
  SUM(Seats) AS Seats,SUM(Passengers) AS Passengers
 FROM ads.t100_ord_capacity GROUP BY MonthKey,CarrierKey,OriginID,DestID
)
SELECT COALESCE(t.MonthKey,o.month_key) AS MonthKey,COALESCE(t.CarrierKey,o.dot_id) AS DotID,
 COALESCE(t.OriginID,o.origin_bts_airport_id) AS OriginID,COALESCE(t.DestID,o.dest_bts_airport_id) AS DestID,
 t.T100Performed,o.source_flight_count AS OnTimeRecords,o.noncancelled_count AS OnTimeNoncancelled,
 CASE WHEN t.MonthKey IS NOT NULL AND o.month_key IS NOT NULL THEN t.T100Performed-o.noncancelled_count END AS Difference,
 CASE WHEN t.MonthKey IS NULL THEN N'仅准点库有记录' WHEN o.month_key IS NULL THEN N'仅T-100有记录' ELSE N'双方有记录' END AS Coverage
FROM t FULL OUTER JOIN dws.t100_ontime_route_monthly o ON o.month_key=t.MonthKey AND o.dot_id=t.CarrierKey
 AND o.origin_bts_airport_id=t.OriginID AND o.dest_bts_airport_id=t.DestID;
GO
CREATE OR ALTER VIEW ads.t100_raw_trace AS
SELECT f.segment_key AS SegmentKey,f.business_key AS BusinessKey,f.month_key AS MonthKey,
 c.unique_code AS CarrierCode,c.carrier_name AS CarrierName,f.carrier_entity AS CarrierEntity,
 o.airport_code AS Origin,d.airport_code AS Dest,f.service_class AS ServiceClass,
 f.aircraft_type AS AircraftType,a.aircraft_name AS AircraftName,f.aircraft_config AS AircraftConfig,
 f.departures_scheduled AS ScheduledDepartures,f.departures_performed AS PerformedDepartures,
 f.seats AS Seats,f.passengers AS Passengers,f.distance_miles AS DistanceMiles,f.quality_mask AS QualityMask,
 f.source_month AS SourceMonth,f.record_no AS RecordNo,s.archive_path AS ArchivePath,s.csv_member AS CsvMember,
 s.archive_sha256 AS ArchiveSHA256,r.row_sha256 AS RawRowSHA256,r.raw_json AS RawJSON,f.batch_id AS BatchID
FROM dwd.fact_t100_segment f
JOIN dwd.dim_t100_carrier c ON c.carrier_key=f.carrier_key
JOIN dwd.dim_t100_airport o ON o.airport_key=f.origin_airport_key
JOIN dwd.dim_t100_airport d ON d.airport_key=f.dest_airport_key
JOIN dwd.dim_t100_aircraft a ON a.aircraft_type=f.aircraft_type
JOIN ods.t100_source_file s ON s.source_file_key=f.source_file_key
JOIN ods.t100_segment_raw r ON r.source_month=f.source_month AND r.record_no=f.record_no;
GO
CREATE OR ALTER VIEW ads.pbi_t100_routes AS SELECT * FROM ads.t100_ord_capacity WHERE MonthKey=202503;
GO
CREATE OR ALTER VIEW ads.pbi_t100_months AS
SELECT month_key AS MonthKey,month_label AS MonthLabel FROM dwd.dim_month WHERE month_key=202503;
GO
CREATE OR ALTER VIEW ads.pbi_t100_carriers AS
SELECT DISTINCT CarrierKey,CarrierCode,CONCAT(CarrierCode,N' · ',CarrierName) AS CarrierLabel FROM ads.pbi_t100_routes;
GO
CREATE OR ALTER VIEW ads.pbi_t100_airports AS
SELECT DISTINCT OtherAirport FROM ads.pbi_t100_routes;
