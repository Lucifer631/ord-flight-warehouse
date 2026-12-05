-- New versioned report views; the single-month report remains on its own views.
IF NOT EXISTS(SELECT 1 FROM sys.extended_properties WHERE class=0 AND name=N'FlightDW.project' AND CONVERT(nvarchar(200),value)=N'ORD-flight-warehouse-trial-v1')
 THROW 51009,'Select the project-owned FlightDW database',1;
GO
CREATE OR ALTER VIEW ads.pbi_t100_v2_months AS
SELECT month_key AS MonthKey,month_label AS MonthLabel,DAY(EOMONTH(month_start)) AS DaysInMonth
FROM dwd.dim_month WHERE month_key BETWEEN 202502 AND 202504;
GO
CREATE OR ALTER VIEW ads.pbi_t100_v2_routes_source AS
SELECT * FROM ads.t100_ord_capacity WHERE MonthKey BETWEEN 202502 AND 202504;
GO
