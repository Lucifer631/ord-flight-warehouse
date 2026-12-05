IF NOT EXISTS(SELECT 1 FROM sys.extended_properties
 WHERE class=0 AND name=N'FlightDW.project' AND CONVERT(nvarchar(200),value)=N'ORD-flight-warehouse-trial-v1')
 THROW 51009,'Select the project-owned FlightDW database before running this script',1;
DECLARE @batch bigint=CONVERT(bigint,SESSION_CONTEXT(N'flight_batch_id'));
IF @batch IS NULL THROW 51000,'Missing batch id',1;
DECLARE @append_only bit=ISNULL(CONVERT(bit,SESSION_CONTEXT(N'flight_append_only')),0);
IF @append_only=1 AND (
    EXISTS(SELECT 1 FROM dwd.fact_flight f JOIN #source_stage s ON s.source_month=f.source_month)
 OR EXISTS(SELECT 1 FROM ods.flight_raw f JOIN #source_stage s ON s.source_month=f.source_month)
 OR EXISTS(SELECT 1 FROM #flight_stage s JOIN dwd.fact_flight f ON f.business_key=s.business_key)
)
 THROW 51011,'Append requires a new source month with new business keys',1;

IF EXISTS(SELECT 1 FROM #flight_stage
 WHERE TRY_CONVERT(int,OriginAirportID) IS NULL OR TRY_CONVERT(int,DestAirportID) IS NULL
    OR TRY_CONVERT(int,DOT_ID_Reporting_Airline) IS NULL)
 THROW 51001,'Invalid source airport or carrier identifiers',1;
IF EXISTS(SELECT OriginAirportID FROM (
 SELECT OriginAirportID,Origin FROM #flight_stage UNION SELECT DestAirportID,Dest FROM #flight_stage
 ) a GROUP BY OriginAirportID HAVING COUNT(*)>1)
 THROW 51002,'One BTS airport id maps to multiple codes',1;
IF EXISTS(SELECT DOT_ID_Reporting_Airline FROM (
 SELECT DISTINCT DOT_ID_Reporting_Airline,Reporting_Airline FROM #flight_stage
 ) a GROUP BY DOT_ID_Reporting_Airline HAVING COUNT(*)>1)
 THROW 51003,'One DOT carrier maps to multiple reporting codes',1;

UPDATE f SET archive_path=s.archive_path
FROM ods.source_file f JOIN #source_stage s ON s.sha256=f.sha256;
INSERT ods.source_file(source_month,archive_name,csv_member,archive_path,sha256,source_rows,archive_bytes)
SELECT s.source_month,s.archive_name,s.csv_member,s.archive_path,s.sha256,s.source_rows,s.archive_bytes
FROM #source_stage s WHERE NOT EXISTS(SELECT 1 FROM ods.source_file f WHERE f.sha256=s.sha256);

SELECT DISTINCT CONVERT(int,OriginAirportID) AS bts_id,Origin AS code INTO #airport_list FROM #flight_stage
UNION SELECT DISTINCT CONVERT(int,DestAirportID),Dest FROM #flight_stage;
CREATE UNIQUE CLUSTERED INDEX IX_airport_list ON #airport_list(bts_id);
IF EXISTS(SELECT 1 FROM #airport_list a LEFT JOIN #airport_ref r ON r.code=a.code WHERE r.code IS NULL)
 THROW 51004,'Airport time zone reference incomplete',1;
UPDATE a SET airport_code=s.code,airport_name=r.name,iana_timezone=r.timezone,
 latitude=r.lat,longitude=r.lon,mapping_method=r.method,mapping_sha256=r.sha256
FROM dwd.dim_airport a JOIN #airport_list s ON s.bts_id=a.bts_airport_id
JOIN #airport_ref r ON r.code=s.code
WHERE @append_only=0;
IF @append_only=1 AND EXISTS(
 SELECT 1 FROM dwd.dim_airport a JOIN #airport_list s ON s.bts_id=a.bts_airport_id
 JOIN #airport_ref r ON r.code=s.code
 WHERE a.iana_timezone<>r.timezone OR (a.airport_code<>s.code AND NOT EXISTS(
  SELECT 1 FROM dwd.ord_airport_code_alias alias
  WHERE alias.bts_airport_id=s.bts_id AND alias.canonical_code=a.airport_code AND alias.source_code=s.code
  AND alias.first_source_month<=(SELECT MIN(source_month) FROM #source_stage)
 ))
) THROW 51012,'Airport code or time zone conflicts with the existing dimension',1;
INSERT dwd.dim_airport(bts_airport_id,airport_code,airport_name,iana_timezone,latitude,longitude,mapping_method,mapping_sha256)
SELECT s.bts_id,s.code,r.name,r.timezone,r.lat,r.lon,r.method,r.sha256
FROM #airport_list s JOIN #airport_ref r ON r.code=s.code
WHERE NOT EXISTS(SELECT 1 FROM dwd.dim_airport a WHERE a.bts_airport_id=s.bts_id);

SELECT DISTINCT CONVERT(int,DOT_ID_Reporting_Airline) AS dot_id,Reporting_Airline AS code
INTO #airline_list FROM #flight_stage;
UPDATE a SET reporting_code=s.code FROM dwd.dim_airline a JOIN #airline_list s ON s.dot_id=a.dot_id
WHERE @append_only=0;
IF @append_only=1 AND EXISTS(
 SELECT 1 FROM dwd.dim_airline a JOIN #airline_list s ON s.dot_id=a.dot_id WHERE a.reporting_code<>s.code
) THROW 51013,'Carrier code conflicts with the existing dimension',1;
INSERT dwd.dim_airline(dot_id,reporting_code)
SELECT s.dot_id,s.code FROM #airline_list s
WHERE NOT EXISTS(SELECT 1 FROM dwd.dim_airline a WHERE a.dot_id=s.dot_id);

SELECT service_date AS full_date INTO #date_list FROM #flight_stage
UNION SELECT departure_date FROM #flight_stage
UNION SELECT arrival_date FROM #flight_stage WHERE arrival_date IS NOT NULL;
INSERT dwd.dim_date(date_key,full_date,year_number,month_number,day_number,weekday_number,is_weekend)
SELECT CONVERT(int,CONVERT(char(8),s.full_date,112)),s.full_date,
 YEAR(s.full_date),MONTH(s.full_date),DAY(s.full_date),
 DATEDIFF(day,'19000101',s.full_date)%7+1,
 CASE WHEN DATEDIFF(day,'19000101',s.full_date)%7>=5 THEN 1 ELSE 0 END
FROM #date_list s WHERE NOT EXISTS(SELECT 1 FROM dwd.dim_date d WHERE d.full_date=s.full_date);

-- Capture BOTH prior and replacement local dates. Source-month boundaries and
-- 2400 rollovers mean source_month alone is not a safe daily-rollup predicate.
SELECT departure_date_key AS date_key INTO #affected_flight_dates FROM dwd.fact_flight
WHERE source_month IN(SELECT source_month FROM #source_stage)
UNION SELECT arrival_date_key FROM dwd.fact_flight WHERE arrival_date_key IS NOT NULL
 AND source_month IN(SELECT source_month FROM #source_stage)
UNION SELECT CONVERT(int,CONVERT(char(8),departure_date,112)) FROM #flight_stage
UNION SELECT CONVERT(int,CONVERT(char(8),arrival_date,112)) FROM #flight_stage WHERE arrival_date IS NOT NULL;
CREATE UNIQUE CLUSTERED INDEX IX_affected_flight_dates ON #affected_flight_dates(date_key);
IF @append_only=0
BEGIN
SELECT DISTINCT n.departure_date_key AS date_key INTO #affected_connection_dates
FROM dwd.fact_connection c JOIN dwd.fact_flight n ON n.flight_key=c.next_flight_key
WHERE c.window_month='2025-03';

DELETE FROM dwd.fact_connection WHERE window_month='2025-03';
DELETE FROM ods.connection_result WHERE window_month='2025-03';
END;
DELETE FROM ods.flight_raw WHERE source_month IN(SELECT source_month FROM #source_stage);
INSERT ods.flight_raw
SELECT s.source_month,s.record_no,f.source_file_key,@batch,
 s.FlightDate,s.DOT_ID_Reporting_Airline,s.Reporting_Airline,s.Flight_Number_Reporting_Airline,
 s.Tail_Number,s.Origin,s.OriginAirportID,s.Dest,s.DestAirportID,s.CRSDepTime,s.CRSArrTime,
 s.DepTime,s.ArrTime,s.DepDelay,s.ArrDelay,s.CRSElapsedTime,s.ActualElapsedTime,
 s.Cancelled,s.Diverted,s.LateAircraftDelay
FROM #flight_stage s JOIN #source_stage p ON p.source_month=s.source_month
JOIN ods.source_file f ON f.sha256=p.sha256;

SELECT s.business_key,s.source_month,s.record_no,f.source_file_key,@batch AS batch_id,
 CONVERT(int,CONVERT(char(8),s.service_date,112)) AS service_date_key,
 CONVERT(int,CONVERT(char(8),s.departure_date,112)) AS departure_date_key,
 CONVERT(int,CONVERT(char(8),s.arrival_date,112)) AS arrival_date_key,
 al.airline_key,o.airport_key AS origin_airport_key,d.airport_key AS dest_airport_key,
 s.Flight_Number_Reporting_Airline AS flight_number,NULLIF(s.Tail_Number,'') AS tail_number,
 CONVERT(tinyint,LEFT(s.CRSDepTime,2))%24 AS departure_hour,
 CASE WHEN s.arrival_date IS NOT NULL THEN CONVERT(tinyint,LEFT(s.CRSArrTime,2))%24 END AS arrival_hour,
 s.scheduled_departure_utc,s.scheduled_arrival_utc,s.actual_departure_utc,s.actual_arrival_utc,
 CONVERT(int,CONVERT(decimal(12,2),NULLIF(s.DepDelay,''))) AS dep_delay_minutes,
 CONVERT(int,CONVERT(decimal(12,2),NULLIF(s.ArrDelay,''))) AS arr_delay_minutes,
 CONVERT(int,CONVERT(decimal(12,2),NULLIF(s.LateAircraftDelay,''))) AS late_aircraft_delay_minutes,
 CONVERT(bit,CONVERT(decimal(4,2),s.Cancelled)) AS is_cancelled,
 CONVERT(bit,CONVERT(decimal(4,2),s.Diverted)) AS is_diverted,
 s.time_status,s.max_residual_minutes
INTO #fact_new
FROM #flight_stage s
JOIN #source_stage p ON p.source_month=s.source_month
JOIN ods.source_file f ON f.sha256=p.sha256
JOIN dwd.dim_airline al ON al.dot_id=CONVERT(int,s.DOT_ID_Reporting_Airline)
JOIN dwd.dim_airport o ON o.bts_airport_id=CONVERT(int,s.OriginAirportID)
JOIN dwd.dim_airport d ON d.bts_airport_id=CONVERT(int,s.DestAirportID);
CREATE UNIQUE CLUSTERED INDEX IX_new_business ON #fact_new(business_key);
IF (SELECT COUNT_BIG(*) FROM #fact_new)<>(SELECT COUNT_BIG(*) FROM #flight_stage)
 THROW 51005,'Dimension joins changed flight row count',1;

UPDATE f SET source_month=s.source_month,record_no=s.record_no,source_file_key=s.source_file_key,
 batch_id=s.batch_id,service_date_key=s.service_date_key,departure_date_key=s.departure_date_key,
 arrival_date_key=s.arrival_date_key,airline_key=s.airline_key,
 origin_airport_key=s.origin_airport_key,dest_airport_key=s.dest_airport_key,
 flight_number=s.flight_number,tail_number=s.tail_number,
 departure_hour=s.departure_hour,arrival_hour=s.arrival_hour,
 scheduled_departure_utc=s.scheduled_departure_utc,scheduled_arrival_utc=s.scheduled_arrival_utc,
 actual_departure_utc=s.actual_departure_utc,actual_arrival_utc=s.actual_arrival_utc,
 dep_delay_minutes=s.dep_delay_minutes,arr_delay_minutes=s.arr_delay_minutes,
 late_aircraft_delay_minutes=s.late_aircraft_delay_minutes,
 is_cancelled=s.is_cancelled,is_diverted=s.is_diverted,time_status=s.time_status,
 max_residual_minutes=s.max_residual_minutes
FROM dwd.fact_flight f JOIN #fact_new s ON s.business_key=f.business_key;
INSERT dwd.fact_flight(
 business_key,source_month,record_no,source_file_key,batch_id,service_date_key,departure_date_key,arrival_date_key,
 airline_key,origin_airport_key,dest_airport_key,flight_number,tail_number,departure_hour,arrival_hour,
 scheduled_departure_utc,scheduled_arrival_utc,actual_departure_utc,actual_arrival_utc,
 dep_delay_minutes,arr_delay_minutes,late_aircraft_delay_minutes,is_cancelled,is_diverted,time_status,max_residual_minutes)
SELECT s.* FROM #fact_new s WHERE NOT EXISTS(SELECT 1 FROM dwd.fact_flight f WHERE f.business_key=s.business_key);
DELETE f FROM dwd.fact_flight f
WHERE source_month IN(SELECT source_month FROM #source_stage)
AND NOT EXISTS(SELECT 1 FROM #fact_new s WHERE s.business_key=f.business_key);
IF EXISTS(SELECT source_month,record_no FROM dwd.fact_flight GROUP BY source_month,record_no HAVING COUNT(*)>1)
 THROW 51006,'Duplicate flight source reference',1;

IF @append_only=0
BEGIN
INSERT ods.connection_result
SELECT '2025-03',s.*,@batch FROM #pair_stage s;
INSERT dwd.fact_connection(
 prev_flight_key,next_flight_key,window_month,owner_month,status,planned_turn_minutes,
 actual_turn_minutes,turn_difference_minutes,blocker_flight_key,batch_id)
SELECT p.flight_key,n.flight_key,'2025-03',s.next_source_month,s.status,
 s.planned_turn_minutes,s.actual_turn_minutes,s.turn_difference_minutes,b.flight_key,@batch
FROM #pair_stage s
JOIN dwd.fact_flight p ON p.source_month=s.prev_source_month AND p.record_no=s.prev_record_no
JOIN dwd.fact_flight n ON n.source_month=s.next_source_month AND n.record_no=s.next_record_no
LEFT JOIN dwd.fact_flight b ON b.source_month=s.blocker_source_month AND b.record_no=s.blocker_record_no;
IF (SELECT COUNT_BIG(*) FROM dwd.fact_connection WHERE window_month='2025-03')<>(SELECT COUNT_BIG(*) FROM #pair_stage)
 THROW 51007,'Connection references changed row count',1;
IF EXISTS(SELECT 1 FROM #pair_stage s LEFT JOIN dwd.fact_flight b
 ON b.source_month=s.blocker_source_month AND b.record_no=s.blocker_record_no
 WHERE s.blocker_record_no IS NOT NULL AND b.flight_key IS NULL)
 THROW 51008,'Missing blocker reference',1;
END;

DELETE FROM dws.flight_daily WHERE date_key IN(SELECT date_key FROM #affected_flight_dates);
;WITH event_rows AS (
 SELECT departure_date_key AS date_key,airline_key,origin_airport_key AS airport_key,
 CAST('departure' AS varchar(12)) AS airport_role,departure_hour AS scheduled_hour,
 is_cancelled,is_diverted,arr_delay_minutes,time_status FROM dwd.fact_flight
 UNION ALL
 SELECT arrival_date_key,airline_key,dest_airport_key,'arrival',arrival_hour,
 is_cancelled,is_diverted,arr_delay_minutes,time_status FROM dwd.fact_flight
 WHERE arrival_date_key IS NOT NULL
)
INSERT dws.flight_daily
SELECT date_key,airline_key,airport_key,airport_role,scheduled_hour,COUNT(*),
 SUM(CONVERT(int,is_cancelled)),SUM(CONVERT(int,is_diverted)),
 SUM(CASE WHEN is_cancelled=0 AND is_diverted=0 AND arr_delay_minutes IS NOT NULL THEN 1 ELSE 0 END),
 SUM(CASE WHEN is_cancelled=0 AND is_diverted=0 AND arr_delay_minutes>=15 THEN 1 ELSE 0 END),
 SUM(CONVERT(bigint,CASE WHEN is_cancelled=0 AND is_diverted=0 THEN COALESCE(arr_delay_minutes,0) ELSE 0 END)),
 SUM(CASE WHEN time_status='trusted' THEN 1 ELSE 0 END)
FROM event_rows WHERE date_key IN(SELECT date_key FROM #affected_flight_dates) GROUP BY date_key,airline_key,airport_key,airport_role,scheduled_hour OPTION(MAXDOP 1,MAX_GRANT_PERCENT=1);

IF @append_only=0
BEGIN
INSERT #affected_connection_dates(date_key)
SELECT DISTINCT n.departure_date_key FROM dwd.fact_connection c JOIN dwd.fact_flight n ON n.flight_key=c.next_flight_key
WHERE c.window_month='2025-03' AND NOT EXISTS(SELECT 1 FROM #affected_connection_dates a WHERE a.date_key=n.departure_date_key);
DELETE FROM dws.connection_daily WHERE date_key IN(SELECT date_key FROM #affected_connection_dates);
INSERT dws.connection_daily
SELECT n.departure_date_key,n.airline_key,n.origin_airport_key,n.departure_hour,c.owner_month,
 COUNT(*),SUM(CASE WHEN c.status='passed' THEN 1 ELSE 0 END),
 SUM(CASE WHEN c.status<>'passed' THEN 1 ELSE 0 END),
 SUM(CASE WHEN c.status IN('intervening_abnormal_leg','unpositioned_blocker') THEN 1 ELSE 0 END),
 SUM(CONVERT(bigint,CASE WHEN c.status='passed' THEN c.planned_turn_minutes ELSE 0 END)),
 SUM(CONVERT(bigint,CASE WHEN c.status='passed' THEN c.actual_turn_minutes ELSE 0 END)),
 SUM(CONVERT(bigint,CASE WHEN c.status='passed' THEN c.turn_difference_minutes ELSE 0 END))
FROM dwd.fact_connection c JOIN dwd.fact_flight n ON n.flight_key=c.next_flight_key
WHERE n.departure_date_key IN(SELECT date_key FROM #affected_connection_dates)
GROUP BY n.departure_date_key,n.airline_key,n.origin_airport_key,n.departure_hour,c.owner_month OPTION(MAXDOP 1,MAX_GRANT_PERCENT=1,LOOP JOIN);
END;
