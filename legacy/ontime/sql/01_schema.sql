IF NOT EXISTS(SELECT 1 FROM sys.extended_properties
 WHERE class=0 AND name=N'FlightDW.project' AND CONVERT(nvarchar(200),value)=N'ORD-flight-warehouse-trial-v1')
 THROW 51009,'Select the project-owned FlightDW database before running this script',1;
IF SCHEMA_ID('ods') IS NULL EXEC('CREATE SCHEMA ods');
IF SCHEMA_ID('dwd') IS NULL EXEC('CREATE SCHEMA dwd');
IF SCHEMA_ID('dws') IS NULL EXEC('CREATE SCHEMA dws');
IF SCHEMA_ID('ads') IS NULL EXEC('CREATE SCHEMA ads');
GO
IF OBJECT_ID('ods.load_batch') IS NULL
CREATE TABLE ods.load_batch (
    batch_id bigint IDENTITY PRIMARY KEY,
    started_utc datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
    finished_utc datetime2(0) NULL,
    status varchar(16) NOT NULL,
    source_root nvarchar(1000) NOT NULL,
    input_sha256 char(64) NOT NULL,
    flight_rows int NULL,
    connection_rows int NULL,
    error_message nvarchar(2000) NULL,
    CONSTRAINT CK_batch_status CHECK(status IN ('running','succeeded','failed'))
);
IF OBJECT_ID('ods.source_file') IS NULL
CREATE TABLE ods.source_file (
    source_file_key int IDENTITY PRIMARY KEY,
    source_month char(7) NOT NULL,
    archive_name nvarchar(200) NOT NULL,
    csv_member nvarchar(200) NOT NULL,
    archive_path nvarchar(1000) NOT NULL,
    sha256 char(64) NOT NULL UNIQUE,
    source_rows int NOT NULL,
    archive_bytes bigint NOT NULL
);
IF OBJECT_ID('ods.flight_raw') IS NULL
CREATE TABLE ods.flight_raw (
    source_month char(7) NOT NULL,
    record_no int NOT NULL,
    source_file_key int NOT NULL REFERENCES ods.source_file(source_file_key),
    batch_id bigint NOT NULL REFERENCES ods.load_batch(batch_id),
    FlightDate varchar(40) NOT NULL,
    DOT_ID_Reporting_Airline varchar(40) NOT NULL,
    Reporting_Airline varchar(40) NOT NULL,
    Flight_Number_Reporting_Airline varchar(40) NOT NULL,
    Tail_Number varchar(40) NOT NULL,
    Origin varchar(40) NOT NULL,
    OriginAirportID varchar(40) NOT NULL,
    Dest varchar(40) NOT NULL,
    DestAirportID varchar(40) NOT NULL,
    CRSDepTime varchar(40) NOT NULL,
    CRSArrTime varchar(40) NOT NULL,
    DepTime varchar(40) NOT NULL,
    ArrTime varchar(40) NOT NULL,
    DepDelay varchar(40) NOT NULL,
    ArrDelay varchar(40) NOT NULL,
    CRSElapsedTime varchar(40) NOT NULL,
    ActualElapsedTime varchar(40) NOT NULL,
    Cancelled varchar(40) NOT NULL,
    Diverted varchar(40) NOT NULL,
    LateAircraftDelay varchar(40) NOT NULL,
    PRIMARY KEY(source_month, record_no)
);
IF OBJECT_ID('dwd.dim_date') IS NULL
CREATE TABLE dwd.dim_date (
    date_key int PRIMARY KEY,
    full_date date NOT NULL UNIQUE,
    year_number smallint NOT NULL,
    month_number tinyint NOT NULL,
    day_number tinyint NOT NULL,
    weekday_number tinyint NOT NULL,
    is_weekend bit NOT NULL
);
IF OBJECT_ID('dwd.dim_airport') IS NULL
CREATE TABLE dwd.dim_airport (
    airport_key int IDENTITY PRIMARY KEY,
    bts_airport_id int NOT NULL UNIQUE,
    airport_code varchar(8) NOT NULL,
    airport_name nvarchar(200) NOT NULL,
    iana_timezone varchar(80) NOT NULL,
    latitude decimal(10,6) NULL,
    longitude decimal(10,6) NULL,
    mapping_method varchar(80) NOT NULL,
    mapping_sha256 char(64) NOT NULL
);
IF OBJECT_ID('dwd.dim_airline') IS NULL
CREATE TABLE dwd.dim_airline (
    airline_key int IDENTITY PRIMARY KEY,
    dot_id int NOT NULL UNIQUE,
    reporting_code varchar(8) NOT NULL
);
IF OBJECT_ID('dwd.fact_flight') IS NULL
CREATE TABLE dwd.fact_flight (
    flight_key bigint IDENTITY PRIMARY KEY,
    business_key char(64) NOT NULL UNIQUE,
    source_month char(7) NOT NULL,
    record_no int NOT NULL,
    source_file_key int NOT NULL REFERENCES ods.source_file(source_file_key),
    batch_id bigint NOT NULL REFERENCES ods.load_batch(batch_id),
    service_date_key int NOT NULL REFERENCES dwd.dim_date(date_key),
    departure_date_key int NOT NULL REFERENCES dwd.dim_date(date_key),
    arrival_date_key int NULL REFERENCES dwd.dim_date(date_key),
    airline_key int NOT NULL REFERENCES dwd.dim_airline(airline_key),
    origin_airport_key int NOT NULL REFERENCES dwd.dim_airport(airport_key),
    dest_airport_key int NOT NULL REFERENCES dwd.dim_airport(airport_key),
    flight_number varchar(12) NOT NULL,
    tail_number varchar(40) NULL,
    departure_hour tinyint NOT NULL,
    arrival_hour tinyint NULL,
    scheduled_departure_utc datetime2(0) NULL,
    scheduled_arrival_utc datetime2(0) NULL,
    actual_departure_utc datetime2(0) NULL,
    actual_arrival_utc datetime2(0) NULL,
    dep_delay_minutes int NULL,
    arr_delay_minutes int NULL,
    late_aircraft_delay_minutes int NULL,
    is_cancelled bit NOT NULL,
    is_diverted bit NOT NULL,
    time_status varchar(48) NOT NULL,
    max_residual_minutes int NULL,
    CONSTRAINT CK_flight_hour CHECK(departure_hour BETWEEN 0 AND 23 AND
                                   (arrival_hour IS NULL OR arrival_hour BETWEEN 0 AND 23))
);
IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID('dwd.fact_flight') AND name='IX_flight_source')
CREATE INDEX IX_flight_source ON dwd.fact_flight(source_month,record_no) INCLUDE(business_key);
IF OBJECT_ID('ods.connection_result') IS NULL
CREATE TABLE ods.connection_result (
    window_month char(7) NOT NULL,
    prev_source_month char(7) NOT NULL,
    prev_record_no int NOT NULL,
    next_source_month char(7) NOT NULL,
    next_record_no int NOT NULL,
    status varchar(48) NOT NULL,
    planned_turn_minutes int NOT NULL,
    actual_turn_minutes int NOT NULL,
    turn_difference_minutes int NOT NULL,
    blocker_source_month char(7) NULL,
    blocker_record_no int NULL,
    fails_airport_mismatch bit NOT NULL,
    fails_departure_order_ambiguous bit NOT NULL,
    fails_planned_time_inversion bit NOT NULL,
    fails_actual_time_inversion bit NOT NULL,
    fails_gap_too_long bit NOT NULL,
    fails_unpositioned_blocker bit NOT NULL,
    fails_intervening_abnormal_leg bit NOT NULL,
    batch_id bigint NOT NULL REFERENCES ods.load_batch(batch_id),
    PRIMARY KEY(window_month,prev_source_month,prev_record_no,next_source_month,next_record_no)
);
IF OBJECT_ID('dwd.fact_connection') IS NULL
CREATE TABLE dwd.fact_connection (
    prev_flight_key bigint NOT NULL REFERENCES dwd.fact_flight(flight_key),
    next_flight_key bigint NOT NULL REFERENCES dwd.fact_flight(flight_key),
    window_month char(7) NOT NULL,
    owner_month char(7) NOT NULL,
    status varchar(48) NOT NULL,
    planned_turn_minutes int NOT NULL,
    actual_turn_minutes int NOT NULL,
    turn_difference_minutes int NOT NULL,
    blocker_flight_key bigint NULL REFERENCES dwd.fact_flight(flight_key),
    batch_id bigint NOT NULL REFERENCES ods.load_batch(batch_id),
    PRIMARY KEY(prev_flight_key,next_flight_key)
);
IF OBJECT_ID('dws.flight_daily') IS NULL
CREATE TABLE dws.flight_daily (
    date_key int NOT NULL REFERENCES dwd.dim_date(date_key),
    airline_key int NOT NULL REFERENCES dwd.dim_airline(airline_key),
    airport_key int NOT NULL REFERENCES dwd.dim_airport(airport_key),
    airport_role varchar(12) NOT NULL,
    scheduled_hour tinyint NOT NULL,
    flight_count int NOT NULL,
    cancelled_count int NOT NULL,
    diverted_count int NOT NULL,
    arrival_delay_sample_count int NOT NULL,
    arrival_delayed_count int NOT NULL,
    arrival_delay_sum bigint NOT NULL,
    trusted_time_count int NOT NULL,
    PRIMARY KEY(date_key,airline_key,airport_key,airport_role,scheduled_hour)
);
IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID('dwd.fact_connection') AND name='UX_connection_passed_prev')
CREATE UNIQUE INDEX UX_connection_passed_prev ON dwd.fact_connection(prev_flight_key) WHERE status='passed';
IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID('dwd.fact_connection') AND name='UX_connection_passed_next')
CREATE UNIQUE INDEX UX_connection_passed_next ON dwd.fact_connection(next_flight_key) WHERE status='passed';
IF OBJECT_ID('dws.connection_daily') IS NULL
CREATE TABLE dws.connection_daily (
    date_key int NOT NULL REFERENCES dwd.dim_date(date_key),
    airline_key int NOT NULL REFERENCES dwd.dim_airline(airline_key),
    airport_key int NOT NULL REFERENCES dwd.dim_airport(airport_key),
    scheduled_hour tinyint NOT NULL,
    owner_month char(7) NOT NULL,
    candidate_count int NOT NULL,
    passed_count int NOT NULL,
    excluded_count int NOT NULL,
    blocked_count int NOT NULL,
    planned_turn_sum bigint NOT NULL,
    actual_turn_sum bigint NOT NULL,
    turn_difference_sum bigint NOT NULL,
    PRIMARY KEY(date_key,airline_key,airport_key,scheduled_hour,owner_month)
);
