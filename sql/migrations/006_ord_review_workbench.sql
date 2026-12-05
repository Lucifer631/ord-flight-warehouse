CREATE SCHEMA app AUTHORIZATION dbo;
GO

CREATE TABLE app.review_rule (
    rule_version varchar(24) NOT NULL PRIMARY KEY,
    departure_delay_min int NOT NULL CHECK (departure_delay_min >= 15),
    additional_turn_min int NOT NULL CHECK (additional_turn_min > 0),
    daily_priority_limit int NOT NULL CHECK (daily_priority_limit BETWEEN 1 AND 100),
    recurring_min_sample int NOT NULL CHECK (recurring_min_sample >= 10),
    recurring_min_hits int NOT NULL CHECK (recurring_min_hits >= 2),
    recurring_min_days int NOT NULL CHECK (recurring_min_days BETWEEN 2 AND 31),
    recurring_min_rate decimal(5,4) NOT NULL CHECK (recurring_min_rate > 0 AND recurring_min_rate <= 1),
    is_active bit NOT NULL
);
CREATE UNIQUE INDEX UX_review_rule_active ON app.review_rule(is_active) WHERE is_active=1;
INSERT app.review_rule VALUES ('ord-review-v1',30,30,10,50,5,4,0.1500,1);

CREATE TABLE app.review_case (
    case_id bigint IDENTITY PRIMARY KEY,
    rule_version varchar(24) NOT NULL REFERENCES app.review_rule(rule_version),
    case_kind varchar(9) NOT NULL CHECK (case_kind IN ('flight','recurring')),
    subject_key varchar(100) NOT NULL,
    review_month char(7) NOT NULL,
    operating_date date NULL,
    carrier_code varchar(8) NOT NULL,
    other_airport varchar(8) NOT NULL,
    title nvarchar(120) NOT NULL,
    priority_rank int NULL CHECK (priority_rank > 0),
    is_priority bit NOT NULL,
    current_evidence bit NOT NULL,
    evidence_changed bit NOT NULL DEFAULT 0,
    evidence_json nvarchar(max) NOT NULL CHECK (ISJSON(evidence_json)=1),
    publication_id bigint NOT NULL REFERENCES ods.collab_refresh(id),
    created_utc datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    review_state varchar(8) NOT NULL DEFAULT 'open' CHECK (review_state IN ('open','claimed','closed')),
    assigned_to nvarchar(60) NULL,
    resolution varchar(30) NULL CHECK (resolution IN ('follow_up','data_issue','insufficient_evidence')),
    review_note nvarchar(1000) NULL,
    closed_utc datetime2 NULL,
    CONSTRAINT UQ_review_case_subject UNIQUE (rule_version,case_kind,subject_key),
    CONSTRAINT CK_review_case_fields CHECK (
        (case_kind='flight' AND operating_date IS NOT NULL AND priority_rank IS NOT NULL)
        OR (case_kind='recurring' AND operating_date IS NULL AND priority_rank IS NULL)
    ),
    CONSTRAINT CK_review_case_state CHECK (
        (review_state='open' AND assigned_to IS NULL AND resolution IS NULL AND review_note IS NULL AND closed_utc IS NULL)
        OR (review_state='claimed' AND assigned_to IS NOT NULL AND resolution IS NULL AND review_note IS NULL AND closed_utc IS NULL)
        OR (review_state='closed' AND assigned_to IS NOT NULL AND resolution IS NOT NULL AND review_note IS NOT NULL AND closed_utc IS NOT NULL)
    )
);
CREATE INDEX IX_review_case_queue
  ON app.review_case(rule_version,review_month,case_kind,current_evidence,review_state,is_priority,operating_date,priority_rank);

CREATE TABLE app.review_event (
    event_id bigint IDENTITY PRIMARY KEY,
    case_id bigint NOT NULL REFERENCES app.review_case(case_id),
    event_kind varchar(9) NOT NULL CHECK (event_kind IN ('generated','claimed','closed')),
    actor nvarchar(60) NOT NULL,
    resolution varchar(30) NULL,
    note nvarchar(1000) NULL,
    happened_utc datetime2 NOT NULL DEFAULT SYSUTCDATETIME(),
    CONSTRAINT UQ_review_event_once UNIQUE (case_id,event_kind)
);

CREATE TABLE app.review_issue_member (
    issue_case_id bigint NOT NULL REFERENCES app.review_case(case_id),
    flight_case_id bigint NOT NULL REFERENCES app.review_case(case_id),
    PRIMARY KEY (issue_case_id,flight_case_id)
);
GO

CREATE OR ALTER VIEW ads.ord_review_monthly AS
SELECT c.review_month AS MonthKey,c.case_kind AS CaseKind,c.carrier_code AS CarrierCode,c.resolution AS Resolution,
       COUNT_BIG(*) AS Cases,
       SUM(CONVERT(bigint,CASE WHEN c.review_state='open' THEN 1 ELSE 0 END)) AS OpenCases,
       SUM(CONVERT(bigint,CASE WHEN c.review_state='claimed' THEN 1 ELSE 0 END)) AS ClaimedCases,
       SUM(CONVERT(bigint,CASE WHEN c.review_state='closed' THEN 1 ELSE 0 END)) AS ClosedCases,
       SUM(CONVERT(bigint,CASE WHEN c.is_priority=1 THEN 1 ELSE 0 END)) AS PriorityCases
FROM app.review_case c WHERE c.current_evidence=1
GROUP BY c.review_month,c.case_kind,c.carrier_code,c.resolution;
GO

CREATE OR ALTER PROCEDURE app.sync_ord_reviews @publication_id bigint
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;
    IF @@TRANCOUNT=0 THROW 51060,'Review publication requires a transaction',1;
    IF APPLOCK_MODE('public','ORDCollaboration.writer','Transaction')<>'Exclusive'
       THROW 51061,'Review publication requires the collaboration writer lock',1;
    IF NOT EXISTS (SELECT 1 FROM ods.collab_refresh WHERE id=@publication_id)
       THROW 51062,'Unknown ORD report publication',1;

    DECLARE @version varchar(24), @departure int, @additional int, @daily_limit int,
            @min_sample int, @min_hits int, @min_days int, @min_rate decimal(5,4);
    SELECT @version=rule_version,@departure=departure_delay_min,@additional=additional_turn_min,
           @daily_limit=daily_priority_limit,@min_sample=recurring_min_sample,
           @min_hits=recurring_min_hits,@min_days=recurring_min_days,@min_rate=recurring_min_rate
    FROM app.review_rule WHERE is_active=1;
    IF @version IS NULL THROW 51063,'Configure an active review rule',1;

    SELECT c.PairID, c.DateKey, cal.MonthKey, cal.Date AS operating_date,
           a.reporting_code AS carrier_code, c.NextDestination AS other_airport,
           c.Hour/4 AS departure_band, clock.departure_delay, clock.arrival_delay, c.TurnDifference,
           CONVERT(bit,CASE WHEN clock.departure_delay>=@departure AND c.TurnDifference>=@additional
                            THEN 1 ELSE 0 END) AS flagged
    INTO #review_base
    FROM dws.ord_v3_connections c
    JOIN ads.ord_v3_calendar cal ON cal.DateKey=c.DateKey
    JOIN dwd.dim_airline a ON a.airline_key=c.AirlineKey
    CROSS APPLY (SELECT DATEDIFF(MINUTE,c.NextScheduledDepartureUTC,c.NextActualDepartureUTC),
                        DATEDIFF(MINUTE,c.PrevScheduledArrivalUTC,c.PrevActualArrivalUTC))
        clock(departure_delay,arrival_delay)
    WHERE c.Status='passed' AND c.PrevDestination='ORD' AND c.NextOrigin='ORD'
      AND c.Hour BETWEEN 0 AND 23
      AND clock.departure_delay-clock.arrival_delay=c.TurnDifference;
    CREATE UNIQUE CLUSTERED INDEX IX_review_base ON #review_base(PairID);

    SELECT MonthKey,carrier_code,other_airport,departure_band, COUNT(*) AS sample_count,
           SUM(CONVERT(int,flagged)) AS hit_count, COUNT(DISTINCT CASE WHEN flagged=1 THEN DateKey END) AS hit_days,
           CONCAT(MonthKey,':',carrier_code,':',other_airport,':',departure_band) AS subject_key
    INTO #review_issue
    FROM #review_base
    GROUP BY MonthKey,carrier_code,other_airport,departure_band
    HAVING COUNT(*)>=@min_sample AND SUM(CONVERT(int,flagged))>=@min_hits
       AND COUNT(DISTINCT CASE WHEN flagged=1 THEN DateKey END)>=@min_days
       AND SUM(CONVERT(decimal(18,4),flagged))>=COUNT(*)*@min_rate;

    CREATE TABLE #review_incoming (
       case_kind varchar(9) COLLATE DATABASE_DEFAULT NOT NULL,
       subject_key varchar(100) COLLATE DATABASE_DEFAULT NOT NULL,
       review_month char(7) COLLATE DATABASE_DEFAULT NOT NULL,
       operating_date date NULL,
       carrier_code varchar(8) COLLATE DATABASE_DEFAULT NOT NULL,
       other_airport varchar(8) COLLATE DATABASE_DEFAULT NOT NULL,
       title nvarchar(120) COLLATE DATABASE_DEFAULT NOT NULL,
       priority_rank int NULL, is_priority bit NOT NULL, evidence_json nvarchar(max) COLLATE DATABASE_DEFAULT NOT NULL,
       PRIMARY KEY(case_kind,subject_key)
    );

    WITH ranked AS (
        SELECT *,ROW_NUMBER() OVER(PARTITION BY DateKey ORDER BY TurnDifference DESC,departure_delay DESC,PairID) AS daily_rank
        FROM #review_base WHERE flagged=1
    )
    INSERT #review_incoming
    SELECT 'flight',b.PairID,b.MonthKey,b.operating_date,b.carrier_code,b.other_airport,
           CONCAT(c.PrevFlight,N' → ',c.NextFlight),b.daily_rank,
           CONVERT(bit,CASE WHEN b.daily_rank<=@daily_limit THEN 1 ELSE 0 END),
           (SELECT c.PairID,c.TailNumber,c.PrevFlight,c.NextFlight,c.PrevRoute,c.NextRoute,
                   c.PlannedTurn,c.ActualTurn,c.TurnDifference,b.arrival_delay AS ArrivalDelay,b.departure_delay AS DepartureDelay,
                   c.PrevCRSArrTime,c.PrevArrTime,c.NextCRSDepTime,c.NextDepTime,c.PrevFlightDate,c.NextFlightDate,
                   c.PrevScheduledArrivalUTC,c.PrevActualArrivalUTC,c.NextScheduledDepartureUTC,c.NextActualDepartureUTC,
                   c.PrevSourceMonth,c.PrevRecordNo,c.PrevMember,c.PrevSHA256,
                   c.NextSourceMonth,c.NextRecordNo,c.NextMember,c.NextSHA256
            FOR JSON PATH,WITHOUT_ARRAY_WRAPPER)
    FROM ranked b JOIN dws.ord_v3_connections c ON c.PairID=b.PairID;

    INSERT #review_incoming
    SELECT 'recurring',g.subject_key,g.MonthKey,NULL,g.carrier_code,g.other_airport,
           CONCAT(g.carrier_code,N' · ORD → ',g.other_airport),NULL,1,
           (SELECT g.sample_count AS SampleCount,g.hit_count AS HitCount,g.hit_days AS HitDays,
                   g.departure_band*4 AS FromHour,g.departure_band*4+4 AS ToHour,
                   CONVERT(decimal(7,4),1.0*g.hit_count/g.sample_count) AS HitRate,
                   JSON_QUERY((SELECT b.PairID FROM #review_base b
                               WHERE b.flagged=1 AND b.MonthKey=g.MonthKey AND b.carrier_code=g.carrier_code
                                 AND b.other_airport=g.other_airport AND b.departure_band=g.departure_band
                               ORDER BY b.PairID FOR JSON PATH)) AS Members
            FOR JSON PATH,WITHOUT_ARRAY_WRAPPER)
    FROM #review_issue g;

    UPDATE c SET current_evidence=0
    FROM app.review_case c
    LEFT JOIN #review_incoming i ON i.case_kind=c.case_kind AND i.subject_key=c.subject_key
    WHERE c.current_evidence=1 AND (c.rule_version<>@version OR i.subject_key IS NULL);

    UPDATE c SET review_month=i.review_month, operating_date=i.operating_date, carrier_code=i.carrier_code,
       other_airport=i.other_airport, title=i.title, priority_rank=i.priority_rank, is_priority=i.is_priority,
       current_evidence=1, publication_id=@publication_id,
       evidence_changed=CASE WHEN c.review_state<>'open'
                  AND HASHBYTES('SHA2_256',c.evidence_json)<>HASHBYTES('SHA2_256',i.evidence_json) THEN 1 ELSE 0 END,
       evidence_json=CASE WHEN c.review_state='open' THEN i.evidence_json ELSE c.evidence_json END
    FROM app.review_case c
    JOIN #review_incoming i ON i.case_kind=c.case_kind AND i.subject_key=c.subject_key
    WHERE c.rule_version=@version;

    DECLARE @created TABLE(case_id bigint PRIMARY KEY);
    INSERT app.review_case(rule_version,case_kind,subject_key,review_month,operating_date,carrier_code,other_airport,
        title,priority_rank,is_priority,current_evidence,evidence_json,publication_id)
    OUTPUT inserted.case_id INTO @created(case_id)
    SELECT @version,i.case_kind,i.subject_key,i.review_month,i.operating_date,i.carrier_code,i.other_airport,
           i.title,i.priority_rank,i.is_priority,1,i.evidence_json,@publication_id
    FROM #review_incoming i
    WHERE NOT EXISTS (SELECT 1 FROM app.review_case c
                      WHERE c.rule_version=@version AND c.case_kind=i.case_kind AND c.subject_key=i.subject_key);

    INSERT app.review_event(case_id,event_kind,actor)
    SELECT case_id,'generated',N'月度发布' FROM @created;

    DELETE m FROM app.review_issue_member m
    JOIN app.review_case issue ON issue.case_id=m.issue_case_id
    WHERE issue.rule_version=@version AND issue.review_state='open' AND issue.current_evidence=1;

    INSERT app.review_issue_member(issue_case_id,flight_case_id)
    SELECT issue.case_id,flight.case_id
    FROM #review_issue g
    JOIN app.review_case issue ON issue.rule_version=@version AND issue.case_kind='recurring'
            AND issue.subject_key=g.subject_key AND issue.review_state='open'
    JOIN #review_base b ON b.flagged=1 AND b.MonthKey=g.MonthKey AND b.carrier_code=g.carrier_code
            AND b.other_airport=g.other_airport AND b.departure_band=g.departure_band
    JOIN app.review_case flight ON flight.rule_version=@version AND flight.case_kind='flight' AND flight.subject_key=b.PairID;

    SELECT @version AS rule_version,
           COUNT(CASE WHEN case_kind='flight' THEN 1 END) AS flight_cases,
           COUNT(CASE WHEN case_kind='recurring' THEN 1 END) AS recurring_cases
    FROM #review_incoming;
END;
