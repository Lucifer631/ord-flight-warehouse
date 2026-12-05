-- Base reporting objects for a new ORD database. Run before the numbered migrations.

IF OBJECT_ID('ods.collab_refresh', 'U') IS NULL
CREATE TABLE ods.collab_refresh (
    id bigint IDENTITY PRIMARY KEY,
    months_json nvarchar(1000),
    finished_utc datetime2 NOT NULL DEFAULT SYSUTCDATETIME()
);
GO

IF OBJECT_ID('dwd.ord_report_connection_v3', 'U') IS NULL
CREATE TABLE dwd.ord_report_connection_v3 (
    [prev_flight_key] bigint NOT NULL,
    [next_flight_key] bigint NOT NULL,
    [window_month] char(7) NOT NULL,
    [owner_month] char(7) NOT NULL,
    [status] varchar(48) NOT NULL,
    [planned_turn_minutes] int NOT NULL,
    [actual_turn_minutes] int NOT NULL,
    [turn_difference_minutes] int NOT NULL,
    [blocker_flight_key] bigint NULL,
    [fails_airport_mismatch] bit NOT NULL,
    [fails_departure_order_ambiguous] bit NOT NULL,
    [fails_planned_time_inversion] bit NOT NULL,
    [fails_actual_time_inversion] bit NOT NULL,
    [fails_gap_too_long] bit NOT NULL,
    [fails_unpositioned_blocker] bit NOT NULL,
    [fails_intervening_abnormal_leg] bit NOT NULL,
    [batch_id] uniqueidentifier NOT NULL DEFAULT ('11111111-2025-0300-0000-000000000003'),
    PRIMARY KEY (prev_flight_key, next_flight_key),
    FOREIGN KEY (prev_flight_key) REFERENCES dwd.fact_flight(flight_key),
    FOREIGN KEY (next_flight_key) REFERENCES dwd.fact_flight(flight_key),
    FOREIGN KEY (blocker_flight_key) REFERENCES dwd.fact_flight(flight_key)
);
GO

IF OBJECT_ID('dws.ord_v3_operations', 'U') IS NULL
CREATE TABLE dws.ord_v3_operations (
    [DateKey] int NULL,
    [AirlineKey] int NOT NULL,
    [Hour] tinyint NULL,
    [Direction] nvarchar(2) NOT NULL,
    [FlightCount] int NULL,
    [DelaySampleCount] int NULL,
    [DelayedCount] int NULL,
    [DelaySum] bigint NULL,
    [CancelledCount] int NULL,
    [DivertedCount] int NULL,
    [TrustedCount] int NULL
);
GO

IF OBJECT_ID('dws.ord_v3_connections', 'U') IS NULL
CREATE TABLE dws.ord_v3_connections (
    [PairID] varchar(49) NOT NULL,
    [DateKey] int NOT NULL,
    [AirlineKey] int NOT NULL,
    [Hour] tinyint NOT NULL,
    [Status] varchar(48) NOT NULL,
    [StatusLabel] nvarchar(8) NOT NULL,
    [TailNumber] varchar(40) NULL,
    [PrevOrigin] varchar(8) NOT NULL,
    [PrevDestination] varchar(8) NOT NULL,
    [NextOrigin] varchar(8) NOT NULL,
    [NextDestination] varchar(8) NOT NULL,
    [PrevFlight] varchar(20) NOT NULL,
    [NextFlight] varchar(20) NOT NULL,
    [PrevRoute] nvarchar(19) NOT NULL,
    [NextRoute] nvarchar(19) NOT NULL,
    [PlannedTurn] int NOT NULL,
    [ActualTurn] int NOT NULL,
    [TurnDifference] int NOT NULL,
    [PrevArrDelay] int NULL,
    [NextDepDelay] int NULL,
    [PrevScheduledArrivalUTC] datetime2(0) NULL,
    [PrevActualArrivalUTC] datetime2(0) NULL,
    [NextScheduledDepartureUTC] datetime2(0) NULL,
    [NextActualDepartureUTC] datetime2(0) NULL,
    [PrevSourceMonth] char(7) NOT NULL,
    [PrevRecordNo] int NOT NULL,
    [NextSourceMonth] char(7) NOT NULL,
    [NextRecordNo] int NOT NULL,
    [PrevArchive] nvarchar(1000) NOT NULL,
    [PrevMember] nvarchar(200) NOT NULL,
    [PrevSHA256] char(64) NOT NULL,
    [NextArchive] nvarchar(1000) NOT NULL,
    [NextMember] nvarchar(200) NOT NULL,
    [NextSHA256] char(64) NOT NULL,
    [PrevFlightDate] varchar(40) NOT NULL,
    [PrevCRSDepTime] varchar(40) NOT NULL,
    [PrevCRSArrTime] varchar(40) NOT NULL,
    [PrevDepTime] varchar(40) NOT NULL,
    [PrevArrTime] varchar(40) NOT NULL,
    [PrevDepDelayRaw] varchar(40) NOT NULL,
    [PrevArrDelayRaw] varchar(40) NOT NULL,
    [NextFlightDate] varchar(40) NOT NULL,
    [NextCRSDepTime] varchar(40) NOT NULL,
    [NextCRSArrTime] varchar(40) NOT NULL,
    [NextDepTime] varchar(40) NOT NULL,
    [NextArrTime] varchar(40) NOT NULL,
    [NextDepDelayRaw] varchar(40) NOT NULL,
    [NextArrDelayRaw] varchar(40) NOT NULL,
    [BlockerSourceMonth] char(7) NULL,
    [BlockerRecordNo] int NULL,
    [BlockerIsCancelled] bit NULL,
    [BlockerIsDiverted] bit NULL,
    [BlockerTimeStatus] varchar(48) NULL,
    [BlockerFlight] varchar(20) NOT NULL,
    [BlockerScheduledDepartureUTC] datetime2(0) NULL,
    [BatchID] uniqueidentifier NOT NULL
);
GO

IF OBJECT_ID('dws.ord_v3_source_quality', 'U') IS NULL
CREATE TABLE dws.ord_v3_source_quality (
    [MonthKey] char(7) NOT NULL,
    [SourceRows] int NULL,
    [TrustedRows] int NULL,
    [TimeConflictRows] int NULL
);
GO

IF OBJECT_ID('dws.t100_v2_report_routes', 'U') IS NULL
CREATE TABLE dws.t100_v2_report_routes (
    [MonthKey] int NOT NULL,
    [CarrierKey] int NOT NULL,
    [CarrierCode] varchar(16) NOT NULL,
    [CarrierName] nvarchar(200) NOT NULL,
    [OriginID] int NOT NULL,
    [DestID] int NOT NULL,
    [Origin] varchar(8) NOT NULL,
    [Dest] varchar(8) NOT NULL,
    [Route] nvarchar(19) NOT NULL,
    [RouteID] varchar(25) NOT NULL,
    [Direction] nvarchar(2) NOT NULL,
    [OtherAirport] varchar(8) NOT NULL,
    [SourceRowCount] int NULL,
    [ValidRowCount] int NULL,
    [ScheduledDepartures] bigint NULL,
    [PerformedDepartures] bigint NULL,
    [Seats] bigint NULL,
    [Passengers] bigint NULL,
    [AvailableSeatMiles] bigint NULL,
    [RevenuePassengerMiles] bigint NULL,
    [OnTimeRecords] bigint NULL,
    [OnTimeNoncancelled] bigint NULL,
    [DepartureDifference] bigint NULL,
    [Coverage] nvarchar(9) NOT NULL,
    [SharedAirlineKey] int NULL
);
GO

CREATE OR ALTER VIEW ads.pbi_airlines AS SELECT airline_key AS AirlineKey,reporting_code AS Code FROM dwd.dim_airline;
GO

CREATE OR ALTER VIEW ads.ord_v3_connection_trace AS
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
FROM dwd.ord_report_connection_v3 c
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

CREATE OR ALTER VIEW ads.ord_v3_operations AS SELECT * FROM dws.ord_v3_operations;
GO

CREATE OR ALTER VIEW ads.ord_v3_connections AS SELECT * FROM dws.ord_v3_connections;
GO

CREATE OR ALTER VIEW ads.ord_v3_source_quality AS SELECT * FROM dws.ord_v3_source_quality;
GO

CREATE OR ALTER VIEW ads.pbi_t100_v2_routes AS SELECT * FROM dws.t100_v2_report_routes;
GO

CREATE OR ALTER VIEW ads.pbi_t100_v2_airports AS SELECT DISTINCT OtherAirport FROM dws.t100_v2_report_routes;
GO

CREATE OR ALTER VIEW ads.pbi_t100_v2_carriers AS SELECT DISTINCT CarrierKey,CarrierCode,CONCAT(CarrierCode,N' · ',CarrierName) AS CarrierLabel FROM dws.t100_v2_report_routes;
GO
