-- Show calendar and capacity months only after their report tables are published.
CREATE OR ALTER VIEW ads.ord_v3_calendar AS
SELECT d.date_key AS DateKey,d.full_date AS Date,d.day_number AS Day,
       d.weekday_number AS Weekday,CONVERT(char(7),d.full_date,126) AS MonthKey
FROM dwd.dim_date d
WHERE EXISTS (
 SELECT 1 FROM dws.ord_v3_source_quality q
 WHERE q.MonthKey=CONVERT(char(7),d.full_date,126)
);
GO
CREATE OR ALTER VIEW ads.pbi_t100_v2_months AS
SELECT d.month_key AS MonthKey,d.month_label AS MonthLabel,DAY(EOMONTH(d.month_start)) AS DaysInMonth
FROM dwd.dim_month d
WHERE EXISTS (
 SELECT 1 FROM dws.t100_v2_report_routes r WHERE r.MonthKey=d.month_key
);
