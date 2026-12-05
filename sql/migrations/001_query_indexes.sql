IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID('dwd.fact_flight') AND name='IX_collab_flight_departure')
CREATE INDEX IX_collab_flight_departure ON dwd.fact_flight(origin_airport_key,departure_date_key,airline_key)
INCLUDE(departure_hour,dep_delay_minutes,is_cancelled,is_diverted,time_status) WITH(MAXDOP=1,SORT_IN_TEMPDB=ON);
GO
IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID('dwd.fact_flight') AND name='IX_collab_flight_arrival')
CREATE INDEX IX_collab_flight_arrival ON dwd.fact_flight(dest_airport_key,arrival_date_key,airline_key)
INCLUDE(arrival_hour,arr_delay_minutes,is_cancelled,is_diverted,time_status) WITH(MAXDOP=1,SORT_IN_TEMPDB=ON);
GO
IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID('dwd.fact_flight') AND name='IX_collab_flight_tail')
CREATE INDEX IX_collab_flight_tail ON dwd.fact_flight(tail_number,actual_departure_utc)
INCLUDE(source_month,record_no,origin_airport_key,dest_airport_key,time_status) WITH(MAXDOP=1,SORT_IN_TEMPDB=ON);
GO
IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID('dwd.ord_report_connection_v3') AND name='IX_collab_connection_month')
CREATE INDEX IX_collab_connection_month ON dwd.ord_report_connection_v3(owner_month,status)
INCLUDE(actual_turn_minutes,planned_turn_minutes) WITH(MAXDOP=1,SORT_IN_TEMPDB=ON);
