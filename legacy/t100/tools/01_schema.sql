IF NOT EXISTS(SELECT 1 FROM sys.extended_properties WHERE class=0 AND name=N'FlightDW.project' AND CONVERT(nvarchar(200),value)=N'ORD-flight-warehouse-trial-v1')
 THROW 51009,'Select the project-owned FlightDW database',1;
GO
IF OBJECT_ID('ods.t100_source_file') IS NULL
CREATE TABLE ods.t100_source_file(
 source_file_key int IDENTITY PRIMARY KEY, source_month char(7) NOT NULL,
 archive_path nvarchar(1000) NOT NULL,csv_member nvarchar(250) NOT NULL,
 archive_sha256 char(64) NOT NULL UNIQUE,archive_bytes bigint NOT NULL,
 source_rows int NOT NULL,downloaded_utc datetimeoffset(0) NOT NULL,landing_url nvarchar(1000) NOT NULL
);
IF OBJECT_ID('ods.t100_load_batch') IS NULL
CREATE TABLE ods.t100_load_batch(
 batch_id bigint IDENTITY PRIMARY KEY,source_month char(7) NOT NULL,
 started_utc datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME(),finished_utc datetime2(0) NULL,
 status varchar(16) NOT NULL CHECK(status IN('running','succeeded','failed')),
 source_sha256 char(64) NOT NULL,rules_version varchar(40) NOT NULL,
 source_rows int NULL,fact_rows int NULL,route_rows int NULL,error_message nvarchar(2000) NULL
);
IF OBJECT_ID('dwd.dim_month') IS NULL
CREATE TABLE dwd.dim_month(month_key int PRIMARY KEY,month_start date NOT NULL UNIQUE,
 year_number smallint NOT NULL,month_number tinyint NOT NULL CHECK(month_number BETWEEN 1 AND 12),month_label nvarchar(20) NOT NULL);
IF OBJECT_ID('dwd.dim_t100_carrier') IS NULL
CREATE TABLE dwd.dim_t100_carrier(
 carrier_key int PRIMARY KEY,unique_code varchar(16) NOT NULL,carrier_name nvarchar(200) NOT NULL,
 shared_airline_key int NULL REFERENCES dwd.dim_airline(airline_key)
);
IF OBJECT_ID('dwd.dim_t100_airport') IS NULL
CREATE TABLE dwd.dim_t100_airport(
 airport_key int PRIMARY KEY,airport_code varchar(8) NOT NULL,city_name nvarchar(200) NOT NULL,
 state_code varchar(8) NOT NULL,state_name nvarchar(100) NOT NULL,
 shared_airport_key int NULL REFERENCES dwd.dim_airport(airport_key)
);
IF OBJECT_ID('dwd.dim_t100_aircraft') IS NULL
CREATE TABLE dwd.dim_t100_aircraft(aircraft_type int PRIMARY KEY,aircraft_name nvarchar(250) NOT NULL);
IF OBJECT_ID('dwd.dim_t100_service') IS NULL
CREATE TABLE dwd.dim_t100_service(service_class char(1) PRIMARY KEY,service_description nvarchar(250) NOT NULL);
IF OBJECT_ID('dwd.dim_t100_configuration') IS NULL
CREATE TABLE dwd.dim_t100_configuration(configuration_code tinyint PRIMARY KEY,configuration_description nvarchar(250) NOT NULL);
IF OBJECT_ID('ods.t100_segment_raw') IS NULL
CREATE TABLE ods.t100_segment_raw(
 source_month char(7) NOT NULL,record_no int NOT NULL,
 source_file_key int NOT NULL REFERENCES ods.t100_source_file(source_file_key),
 batch_id bigint NOT NULL REFERENCES ods.t100_load_batch(batch_id),
 row_sha256 char(64) NOT NULL,business_key char(64) NOT NULL,
 raw_json nvarchar(max) NOT NULL CHECK(ISJSON(raw_json)=1),
 PRIMARY KEY(source_month,record_no)
);
IF OBJECT_ID('dwd.fact_t100_segment') IS NULL
CREATE TABLE dwd.fact_t100_segment(
 segment_key bigint IDENTITY PRIMARY KEY,business_key char(64) NOT NULL UNIQUE,
 source_month char(7) NOT NULL,record_no int NOT NULL,
 source_file_key int NOT NULL REFERENCES ods.t100_source_file(source_file_key),
 batch_id bigint NOT NULL REFERENCES ods.t100_load_batch(batch_id),
 month_key int NOT NULL REFERENCES dwd.dim_month(month_key),
 carrier_key int NOT NULL REFERENCES dwd.dim_t100_carrier(carrier_key),
 carrier_entity varchar(12) NOT NULL,carrier_region varchar(4) NOT NULL,
 origin_airport_key int NOT NULL REFERENCES dwd.dim_t100_airport(airport_key),
 dest_airport_key int NOT NULL REFERENCES dwd.dim_t100_airport(airport_key),
 origin_airport_seq_id int NOT NULL,dest_airport_seq_id int NOT NULL,
 aircraft_type int NOT NULL REFERENCES dwd.dim_t100_aircraft(aircraft_type),aircraft_group tinyint NOT NULL,
 aircraft_config tinyint NOT NULL REFERENCES dwd.dim_t100_configuration(configuration_code),
 service_class char(1) NOT NULL REFERENCES dwd.dim_t100_service(service_class),
 departures_scheduled bigint NOT NULL,departures_performed bigint NOT NULL,
 payload_lb bigint NOT NULL,seats bigint NOT NULL,passengers bigint NOT NULL,
 freight_lb bigint NOT NULL,mail_lb bigint NOT NULL,distance_miles int NOT NULL,
 ramp_minutes bigint NOT NULL,air_minutes bigint NOT NULL,quality_mask int NOT NULL,
 CONSTRAINT CK_t100_nonnegative CHECK(departures_scheduled>=0 AND departures_performed>=0 AND payload_lb>=0
  AND seats>=0 AND passengers>=0 AND freight_lb>=0 AND mail_lb>=0 AND distance_miles>=0 AND ramp_minutes>=0 AND air_minutes>=0),
 CONSTRAINT FK_t100_raw FOREIGN KEY(source_month,record_no) REFERENCES ods.t100_segment_raw(source_month,record_no)
);
IF OBJECT_ID('dws.t100_route_monthly') IS NULL
CREATE TABLE dws.t100_route_monthly(
 month_key int NOT NULL REFERENCES dwd.dim_month(month_key),
 carrier_key int NOT NULL REFERENCES dwd.dim_t100_carrier(carrier_key),
 origin_airport_key int NOT NULL REFERENCES dwd.dim_t100_airport(airport_key),dest_airport_key int NOT NULL REFERENCES dwd.dim_t100_airport(airport_key),
 service_class char(1) NOT NULL,aircraft_config tinyint NOT NULL,
 source_row_count int NOT NULL,valid_route_row_count int NOT NULL,
 departures_scheduled bigint NOT NULL,departures_performed bigint NOT NULL,seats bigint NOT NULL,passengers bigint NOT NULL,
 available_seat_miles bigint NOT NULL,revenue_passenger_miles bigint NOT NULL,
 PRIMARY KEY(month_key,carrier_key,origin_airport_key,dest_airport_key,service_class,aircraft_config)
);
IF OBJECT_ID('dws.t100_ontime_route_monthly') IS NULL
CREATE TABLE dws.t100_ontime_route_monthly(
 month_key int NOT NULL,dot_id int NOT NULL,origin_bts_airport_id int NOT NULL,dest_bts_airport_id int NOT NULL,
 source_flight_count bigint NOT NULL,noncancelled_count bigint NOT NULL,cancelled_count bigint NOT NULL,diverted_count bigint NOT NULL,
 PRIMARY KEY(month_key,dot_id,origin_bts_airport_id,dest_bts_airport_id)
);
