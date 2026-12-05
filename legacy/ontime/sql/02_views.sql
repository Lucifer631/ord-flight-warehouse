IF NOT EXISTS(SELECT 1 FROM sys.extended_properties
 WHERE class=0 AND name=N'FlightDW.project' AND CONVERT(nvarchar(200),value)=N'ORD-flight-warehouse-trial-v1')
 THROW 51009,'Select the project-owned FlightDW database before running this script',1;
GO
CREATE OR ALTER VIEW ads.airport_operations AS
SELECT dt.full_date, dt.year_number, dt.month_number, dt.weekday_number,
       a.airport_code, a.airport_name, al.reporting_code, s.airport_role,
       s.scheduled_hour, s.flight_count, s.cancelled_count, s.diverted_count,
       s.arrival_delay_sample_count, s.arrival_delayed_count, s.arrival_delay_sum,
       s.trusted_time_count,
       CAST(1.0*s.arrival_delayed_count/NULLIF(s.arrival_delay_sample_count,0) AS decimal(12,6)) AS arrival_delay_rate,
       CASE WHEN s.arrival_delay_sample_count>=30 THEN CAST(1.0*s.arrival_delay_sum/s.arrival_delay_sample_count AS decimal(12,3)) END AS mean_arrival_delay_minutes,
       CAST(1.0*s.cancelled_count/NULLIF(s.flight_count,0) AS decimal(12,6)) AS cancellation_rate
FROM dws.flight_daily s
JOIN dwd.dim_date dt ON dt.date_key=s.date_key
JOIN dwd.dim_airport a ON a.airport_key=s.airport_key
JOIN dwd.dim_airline al ON al.airline_key=s.airline_key;
GO
CREATE OR ALTER VIEW ads.ord_operations AS
SELECT * FROM ads.airport_operations WHERE airport_code='ORD';
GO
CREATE OR ALTER VIEW ads.connection_analysis AS
SELECT dt.full_date, a.airport_code, al.reporting_code, s.scheduled_hour,
       s.owner_month, s.candidate_count, s.passed_count, s.excluded_count,
       s.blocked_count, s.planned_turn_sum, s.actual_turn_sum, s.turn_difference_sum,
       CAST(1.0*s.passed_count/NULLIF(s.candidate_count,0) AS decimal(12,6)) AS pass_rate,
       CASE WHEN s.passed_count>=30 THEN CAST(1.0*s.planned_turn_sum/s.passed_count AS decimal(12,3)) END AS mean_planned_turn_minutes,
       CASE WHEN s.passed_count>=30 THEN CAST(1.0*s.actual_turn_sum/s.passed_count AS decimal(12,3)) END AS mean_actual_turn_minutes,
       CASE WHEN s.passed_count>=30 THEN CAST(1.0*s.turn_difference_sum/s.passed_count AS decimal(12,3)) END AS mean_turn_difference_minutes
FROM dws.connection_daily s
JOIN dwd.dim_date dt ON dt.date_key=s.date_key
JOIN dwd.dim_airport a ON a.airport_key=s.airport_key
JOIN dwd.dim_airline al ON al.airline_key=s.airline_key;
GO
CREATE OR ALTER VIEW ads.ord_connections AS
SELECT * FROM ads.connection_analysis WHERE airport_code='ORD';
GO
CREATE OR ALTER VIEW ads.connection_trace AS
SELECT c.prev_flight_key,c.next_flight_key,c.window_month,c.owner_month,c.status,
       c.planned_turn_minutes,c.actual_turn_minutes,c.turn_difference_minutes,
       p.tail_number,pa.airport_code AS prev_origin,ph.airport_code AS prev_destination,
       nh.airport_code AS next_origin,na.airport_code AS next_destination,
       pl.reporting_code AS prev_airline,nl.reporting_code AS next_airline,
       p.flight_number AS prev_flight_number,n.flight_number AS next_flight_number,
       p.arr_delay_minutes AS prev_arr_delay_minutes,n.dep_delay_minutes AS next_dep_delay_minutes,
       p.actual_arrival_utc AS prev_actual_arrival_utc,
       n.actual_departure_utc AS next_actual_departure_utc,
       p.source_month AS prev_source_month,p.record_no AS prev_record_no,
       ps.archive_path AS prev_archive_path,ps.csv_member AS prev_csv_member,ps.sha256 AS prev_source_sha256,
       n.source_month AS next_source_month,n.record_no AS next_record_no,
       ns.archive_path AS next_archive_path,ns.csv_member AS next_csv_member,ns.sha256 AS next_source_sha256,
       c.blocker_flight_key,b.source_month AS blocker_source_month,b.record_no AS blocker_record_no,
       b.is_cancelled AS blocker_is_cancelled,b.is_diverted AS blocker_is_diverted,
       b.time_status AS blocker_time_status,c.batch_id
FROM dwd.fact_connection c
JOIN dwd.fact_flight p ON p.flight_key=c.prev_flight_key
JOIN dwd.fact_flight n ON n.flight_key=c.next_flight_key
LEFT JOIN dwd.fact_flight b ON b.flight_key=c.blocker_flight_key
JOIN dwd.dim_airport pa ON pa.airport_key=p.origin_airport_key
JOIN dwd.dim_airport ph ON ph.airport_key=p.dest_airport_key
JOIN dwd.dim_airport nh ON nh.airport_key=n.origin_airport_key
JOIN dwd.dim_airport na ON na.airport_key=n.dest_airport_key
JOIN dwd.dim_airline pl ON pl.airline_key=p.airline_key
JOIN dwd.dim_airline nl ON nl.airline_key=n.airline_key
JOIN ods.source_file ps ON ps.source_file_key=p.source_file_key
JOIN ods.source_file ns ON ns.source_file_key=n.source_file_key;
GO
CREATE OR ALTER VIEW ads.flight_trace AS
SELECT f.flight_key,f.business_key,f.time_status,f.batch_id AS fact_batch_id,
       f.service_date_key,f.departure_date_key,f.arrival_date_key,
       f.scheduled_departure_utc,f.scheduled_arrival_utc,
       f.actual_departure_utc,f.actual_arrival_utc,
       f.max_residual_minutes,s.archive_path,s.csv_member,s.sha256,r.*
FROM dwd.fact_flight f
JOIN ods.source_file s ON s.source_file_key=f.source_file_key
JOIN ods.flight_raw r ON r.source_month=f.source_month AND r.record_no=f.record_no;
