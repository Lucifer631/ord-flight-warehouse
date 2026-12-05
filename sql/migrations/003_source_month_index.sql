IF NOT EXISTS(SELECT 1 FROM sys.indexes WHERE object_id=OBJECT_ID('dwd.fact_flight') AND name='IX_collab_flight_month_quality')
CREATE INDEX IX_collab_flight_month_quality ON dwd.fact_flight(source_month,time_status) WITH(MAXDOP=1,SORT_IN_TEMPDB=ON);
