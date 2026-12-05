"""Load the verified February-April 2025 trial into a local SQL Server warehouse."""

import argparse
from contextlib import closing
import csv
from datetime import date, datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import re
import time
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pyarrow.parquet as pq
import pyodbc

pyodbc.pooling = False

PROJECT_MARKER = "ORD-flight-warehouse-trial-v1"
MONTHS = ("2025-02", "2025-03", "2025-04")
HERE = Path(__file__).resolve().parent
import sys
sys.path.insert(0,str(HERE.parents[1]/'scripts'))
from common import settings
CFG=settings()
RAW_FIELDS = (
    "FlightDate", "DOT_ID_Reporting_Airline", "Reporting_Airline",
    "Flight_Number_Reporting_Airline", "Tail_Number", "Origin", "OriginAirportID",
    "Dest", "DestAirportID", "CRSDepTime", "CRSArrTime", "DepTime", "ArrTime",
    "DepDelay", "ArrDelay", "CRSElapsedTime", "ActualElapsedTime", "Cancelled",
    "Diverted", "LateAircraftDelay",
)
BUSINESS_FIELDS = ("FlightDate", "DOT_ID_Reporting_Airline",
                   "Flight_Number_Reporting_Airline", "OriginAirportID",
                   "DestAirportID", "CRSDepTime")
UTC_FIELDS = ("scheduled_departure_utc", "scheduled_arrival_utc",
              "actual_departure_utc", "actual_arrival_utc")
FAILURES = ("airport_mismatch", "departure_order_ambiguous", "planned_time_inversion",
            "actual_time_inversion", "gap_too_long", "unpositioned_blocker",
            "intervening_abnormal_leg")
PAIR_FIELDS = ("prev_source_month", "prev_record_no", "next_source_month", "next_record_no",
               "status", "planned_turn_minutes", "actual_turn_minutes", "turn_difference_minutes",
               "blocker_source_month", "blocker_record_no", *(f"fails_{name}" for name in FAILURES))
FLIGHT_STAGE = [
    ("source_month", "char(7)", pyodbc.SQL_VARCHAR, 7),
    ("record_no", "int", pyodbc.SQL_INTEGER, 10),
    ("business_key", "char(64)", pyodbc.SQL_VARCHAR, 64),
    *((field, "varchar(40)", pyodbc.SQL_VARCHAR, 40) for field in RAW_FIELDS),
    ("service_date", "date", pyodbc.SQL_TYPE_DATE, 10),
    ("departure_date", "date", pyodbc.SQL_TYPE_DATE, 10),
    ("arrival_date", "date NULL", pyodbc.SQL_TYPE_DATE, 10),
    *((field, "datetime2(0) NULL", pyodbc.SQL_TYPE_TIMESTAMP, 19) for field in UTC_FIELDS),
    ("time_status", "varchar(48)", pyodbc.SQL_VARCHAR, 48),
    ("max_residual_minutes", "int NULL", pyodbc.SQL_INTEGER, 10),
]
PAIR_STAGE = [
    (field,
     "char(7) NULL" if field.endswith("source_month") else
     "varchar(48)" if field == "status" else
     "bit" if field.startswith("fails_") else "int NULL",
     pyodbc.SQL_VARCHAR if field.endswith("source_month") or field == "status" else
     pyodbc.SQL_BIT if field.startswith("fails_") else pyodbc.SQL_INTEGER,
     48 if field == "status" else 7 if field.endswith("source_month") else 10)
    for field in PAIR_FIELDS
]


def log(message):
    print(f"{datetime.now().isoformat(timespec='seconds')} {message}", flush=True)


def execute_script(connection, path):
    for part in re.split(r"(?im)^\s*GO\s*$", path.read_text(encoding="utf-8-sig")):
        if part.strip():
            connection.execute(part)


def connect(server, database, autocommit=True):
    return pyodbc.connect(
        "DRIVER={ODBC Driver 18 for SQL Server};"
        f"SERVER={server};DATABASE={database};Trusted_Connection=yes;"
        "Encrypt=yes;TrustServerCertificate=yes;UseFMTONLY=Yes;"
        "APP=ORDFlightWarehouse;",
        autocommit=autocommit, timeout=15,
    )


def release_loader(connection):
    try:
        if not connection.autocommit:
            connection.rollback()
            connection.autocommit = True
        connection.execute(
            "EXEC sys.sp_releaseapplock @Resource=N'ORDFlightWarehouse.loader', @LockOwner='Session'"
        )
    finally:
        connection.close()


def ensure_database(server, database):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,62}", database):
        raise ValueError("Invalid database name")
    with closing(connect(server, "master")) as master:
        exists = master.execute("SELECT DB_ID(?)", database).fetchone()[0]
        if exists is None:
            master.execute(f"CREATE DATABASE [{database}]")
            master.execute(f"ALTER DATABASE [{database}] SET RECOVERY SIMPLE")
            with closing(connect(server, database)) as created:
                created.execute(
                    "EXEC sys.sp_addextendedproperty @name=N'FlightDW.project', @value=?",
                    PROJECT_MARKER,
                )
                for name, kind in created.execute("SELECT name,type_desc FROM sys.database_files").fetchall():
                    size = 512 if kind == "LOG" else 256
                    literal = name.replace("'", "''")
                    created.execute(
                        f"ALTER DATABASE [{database}] MODIFY FILE "
                        f"(NAME=N'{literal}', SIZE={size}MB, FILEGROWTH=128MB)"
                    )
            log(f"Created project database {database}")
    connection = connect(server, database)
    marker = connection.execute(
        "SELECT CONVERT(nvarchar(200),value) FROM sys.extended_properties "
        "WHERE class=0 AND name=N'FlightDW.project'"
    ).fetchone()
    if not marker or marker[0] != PROJECT_MARKER:
        connection.close()
        raise ValueError("Database does not carry this project's ownership marker")
    connection.execute("SET NOCOUNT ON; SET XACT_ABORT ON;")
    lock = connection.execute(
        "DECLARE @rc int; EXEC @rc=sys.sp_getapplock "
        "@Resource=N'ORDFlightWarehouse.loader', @LockMode='Exclusive', "
        "@LockOwner='Session', @LockTimeout=0; SELECT @rc;"
    ).fetchone()[0]
    if lock < 0:
        connection.close()
        raise RuntimeError("Another warehouse load is already running")
    try:
        execute_script(connection, HERE / "sql/01_schema.sql")
        execute_script(connection, HERE / "sql/02_views.sql")
        connection.execute(
            "UPDATE ods.load_batch SET status='failed',finished_utc=SYSUTCDATETIME(),"
            "error_message=N'Previous loader ended before recording completion' "
            "WHERE status='running'"
        )
    except Exception:
        release_loader(connection)
        raise
    return connection


def create_stage(connection, table, fields):
    columns = ",".join(
        f"[{name}] {re.sub(r'(varchar|char)\(\d+\)', r'\g<0> COLLATE DATABASE_DEFAULT', sql_type)}"
        for name, sql_type, _, _ in fields
    )
    connection.execute(f"CREATE TABLE {table} ({columns})")


def append_stage(connection, table, fields, values):
    cursor = connection.cursor()
    cursor.fast_executemany = True
    cursor.setinputsizes([(kind, length, 0) for _, _, kind, length in fields])
    columns = ",".join(f"[{field[0]}]" for field in fields)
    placeholders = ",".join("?" for _ in fields)
    cursor.executemany(f"INSERT INTO {table} ({columns}) VALUES({placeholders})", values)
    connection.commit()
    cursor.close()


def sha256_file(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def flight_values(row, zones):
    service_date = date.fromisoformat(row["FlightDate"])
    departure_date = service_date + timedelta(days=row["CRSDepTime"] == "2400")
    scheduled_dep = row["scheduled_departure_utc"] or row["blocker_scheduled_departure_utc"]
    scheduled_arr = row["scheduled_arrival_utc"]
    if scheduled_arr is None and scheduled_dep and row["CRSElapsedTime"]:
        elapsed = float(row["CRSElapsedTime"])
        clock = row["CRSArrTime"]
        if elapsed > 0 and elapsed.is_integer() and len(clock) == 4 and clock.isdigit():
            possible = scheduled_dep + timedelta(minutes=elapsed)
            local = possible.astimezone(zones[row["Dest"]])
            expected = (int(clock[:2]) * 60 + int(clock[2:])) % 1440
            delta = abs(local.hour * 60 + local.minute - expected)
            if min(delta, 1440 - delta) <= 5:
                scheduled_arr = possible
    arrival_date = scheduled_arr.astimezone(zones[row["Dest"]]).date() if scheduled_arr else None
    utc = [scheduled_dep, scheduled_arr, row["actual_departure_utc"], row["actual_arrival_utc"]]
    utc = [value.astimezone(timezone.utc).replace(tzinfo=None) if value else None for value in utc]
    business_key = hashlib.sha256(
        "\x1f".join(row[name] for name in BUSINESS_FIELDS).encode("utf-8")
    ).hexdigest()
    return (row["source_month"], row["record_no"], business_key,
            *(row[name] for name in RAW_FIELDS), service_date, departure_date, arrival_date,
            *utc, row["time_status"], row["max_residual_minutes"])


def stage_flights(connection, source, zones, months, append_values=append_stage, finish_values=None):
    profiles = {}
    for month in months:
        profile = json.loads((source / f"data/checks/bts_{month}.json").read_text(encoding="utf-8"))
        archive = source / f"data/raw/bts_{month}.zip"
        if sha256_file(archive) != profile["sha256"]:
            raise ValueError(f"Original archive hash mismatch for {month}")
        if pq.ParquetFile(source / f"data/staging/legs_{month}.parquet").metadata.num_rows != profile["counts"]["rows"]:
            raise ValueError(f"Unexpected processed row count for {month}")
        profiles[month] = profile
        with ZipFile(archive) as zipped:
            with zipped.open(profile["source_member"]) as raw:
                reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
                header = next(reader)
                indexes = [header.index(name) for name in RAW_FIELDS]
                count = 0
                for batch in pq.ParquetFile(source / f"data/staging/legs_{month}.parquet").iter_batches(batch_size=10000):
                    values = []
                    for row in batch.to_pylist():
                        original = next(reader)
                        count += 1
                        if row["source_month"] != month or row["record_no"] != count:
                            raise ValueError(f"Processed source reference mismatch for {month} record {count}")
                        if [row[name] for name in RAW_FIELDS] != [original[i].strip() for i in indexes]:
                            raise ValueError(f"Processed raw field mismatch for {month} record {count}")
                        values.append(flight_values(row, zones))
                    append_values(connection, "#flight_stage", FLIGHT_STAGE, values)
                    if count % 100000 == 0:
                        log(f"Staged {month}: {count:,} rows, original fields verified")
                if count != profile["counts"]["rows"] or next(reader, None) is not None:
                    raise ValueError(f"Incomplete source traversal for {month}")
        log(f"Finished staging {month}: {count:,}")
    if finish_values:
        finish_values(connection)
    connection.execute("CREATE UNIQUE INDEX IX_stage_business ON #flight_stage(business_key)")
    connection.execute("CREATE UNIQUE INDEX IX_stage_reference ON #flight_stage(source_month,record_no)")
    connection.commit()
    return profiles


def stage_pairs(connection, source):
    path = source / "data/staging/pairs_2025-03.parquet"
    total = 0
    for batch in pq.ParquetFile(path).iter_batches(batch_size=10000, columns=list(PAIR_FIELDS)):
        values = [tuple(row[name] for name in PAIR_FIELDS) for row in batch.to_pylist()]
        append_stage(connection, "#pair_stage", PAIR_STAGE, values)
        total += len(values)
    connection.execute("CREATE UNIQUE INDEX IX_pair_stage ON #pair_stage(prev_source_month,prev_record_no,next_source_month,next_record_no)")
    connection.commit()
    log(f"Finished staging connection results: {total:,}")
    return total


def stage_references(connection, source, mapping, profiles, mapping_path=None):
    connection.execute(
        "CREATE TABLE #source_stage(source_month char(7) COLLATE DATABASE_DEFAULT PRIMARY KEY,"
        "archive_name nvarchar(200),csv_member nvarchar(200),archive_path nvarchar(1000),"
        "sha256 char(64) COLLATE DATABASE_DEFAULT,source_rows int,archive_bytes bigint)"
    )
    for month, item in profiles.items():
        connection.execute(
            "INSERT #source_stage VALUES(?,?,?,?,?,?,?)", month, item["source_archive"],
            item["source_member"], str(source / "data/raw" / item["source_archive"]),
            item["sha256"], item["counts"]["rows"], item["archive_bytes"],
        )
    connection.execute(
        "CREATE TABLE #airport_ref(code varchar(8) COLLATE DATABASE_DEFAULT PRIMARY KEY,name nvarchar(200),"
        "timezone varchar(80) COLLATE DATABASE_DEFAULT,lat decimal(10,6),lon decimal(10,6),"
        "method varchar(80),sha256 char(64))"
    )
    digest = sha256_file(mapping_path or source / "data/checks/airport_timezones.json")
    for code, row in mapping["airports"].items():
        if row["status"] != "mapped":
            raise ValueError(f"Unmapped airport {code}")
        connection.execute(
            "INSERT #airport_ref VALUES(?,?,?,?,?,?,?)", code, row["airport_name"],
            row["timezone"], row.get("latitude"), row.get("longitude"), row["method"], digest,
        )
    connection.commit()


def publish(connection, batch_id):
    connection.execute("EXEC sys.sp_set_session_context @key=N'flight_batch_id',@value=?", batch_id)
    execute_script(connection, HERE / "sql/03_publish.sql")


def query_rows(connection, sql):
    cursor = connection.execute(sql)
    columns = [description[0] for description in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def validation(connection):
    result = {}
    result["counts"] = {
        name: connection.execute(f"SELECT COUNT_BIG(*) FROM {name}").fetchone()[0]
        for name in ("ods.flight_raw", "ods.connection_result", "dwd.dim_date", "dwd.dim_airport",
                     "dwd.dim_airline", "dwd.fact_flight", "dwd.fact_connection",
                     "dws.flight_daily", "dws.connection_daily")
    }
    result["monthly_flights"] = query_rows(connection, """
        SELECT source_month,COUNT_BIG(*) AS rows,SUM(CONVERT(bigint,is_cancelled)) AS cancelled,
          SUM(CONVERT(bigint,is_diverted)) AS diverted,
          SUM(CONVERT(bigint,CASE WHEN time_status='trusted' THEN 1 ELSE 0 END)) AS trusted,
          SUM(CONVERT(bigint,COALESCE(arr_delay_minutes,0))) AS signed_arrival_delay_sum,
          SUM(CONVERT(bigint,CASE WHEN arrival_date_key IS NULL THEN 1 ELSE 0 END)) AS missing_arrival_date
        FROM dwd.fact_flight GROUP BY source_month ORDER BY source_month
    """)
    result["march_connection_status"] = query_rows(connection, """
        SELECT status,COUNT_BIG(*) AS rows FROM dwd.fact_connection
        WHERE owner_month='2025-03' GROUP BY status ORDER BY status
    """)
    result["ord_march_connections"] = query_rows(connection, """
        SELECT c.status,COUNT_BIG(*) AS rows FROM dwd.fact_connection c
        JOIN dwd.fact_flight p ON p.flight_key=c.prev_flight_key
        JOIN dwd.fact_flight n ON n.flight_key=c.next_flight_key
        JOIN dwd.dim_airport a ON a.airport_key=p.dest_airport_key
        JOIN dwd.dim_airport b ON b.airport_key=n.origin_airport_key
        WHERE c.owner_month='2025-03' AND (a.airport_code='ORD' OR b.airport_code='ORD')
        GROUP BY c.status ORDER BY c.status
    """)
    result["dws_flight_roles"] = query_rows(connection, """
        SELECT airport_role,SUM(CONVERT(bigint,flight_count)) AS rows,
          SUM(CONVERT(bigint,arrival_delay_sample_count)) AS delay_samples,
          SUM(CONVERT(bigint,arrival_delayed_count)) AS delayed,
          SUM(arrival_delay_sum) AS delay_sum FROM dws.flight_daily
        GROUP BY airport_role ORDER BY airport_role
    """)
    result["dws_connections"] = query_rows(connection, """
        SELECT owner_month,SUM(CONVERT(bigint,candidate_count)) AS candidates,
          SUM(CONVERT(bigint,passed_count)) AS passed,SUM(CONVERT(bigint,excluded_count)) AS excluded,
          SUM(planned_turn_sum) AS planned_sum,SUM(actual_turn_sum) AS actual_sum,
          SUM(turn_difference_sum) AS difference_sum FROM dws.connection_daily
        GROUP BY owner_month ORDER BY owner_month
    """)
    digest = hashlib.sha256()
    cursor = connection.execute("SELECT flight_key,business_key FROM dwd.fact_flight ORDER BY flight_key")
    while rows := cursor.fetchmany(10000):
        for key, business in rows:
            digest.update(f"{key}|{business}\n".encode("ascii"))
    result["stable_flight_key_sha256"] = digest.hexdigest()
    for table, order in (("dws.flight_daily", "date_key,airline_key,airport_key,airport_role,scheduled_hour"),
                         ("dws.connection_daily", "date_key,airline_key,airport_key,scheduled_hour,owner_month")):
        digest = hashlib.sha256()
        cursor = connection.execute(f"SELECT * FROM {table} ORDER BY {order}")
        while rows := cursor.fetchmany(10000):
            for row in rows:
                digest.update((json.dumps(list(row), separators=(",", ":")) + "\n").encode("utf-8"))
        result[table + "_sha256"] = digest.hexdigest()
    return result


def check_reconciliation(connection, source, actual, pair_rows):
    source_counts = [
        json.loads((source / f"data/checks/bts_{month}.json").read_text())["counts"]
        for month in MONTHS
    ]
    total = sum(item["rows"] for item in source_counts)
    for name in ("ods.flight_raw", "dwd.fact_flight"):
        if actual["counts"][name] != total:
            raise ValueError(f"Row count mismatch in {name}")
    for name in ("ods.connection_result", "dwd.fact_connection"):
        if actual["counts"][name] != pair_rows:
            raise ValueError(f"Row count mismatch in {name}")
    expected = json.loads((source / "data/checks/pairs_2025-03.json").read_text())
    for key, field in (("march_connection_status", "pairs_owned_by_target_successor"),
                       ("ord_march_connections", "hub_involvement_owned_by_target_successor")):
        got = {row["status"]: row["rows"] for row in actual[key]}
        if got != expected[field]["by_status"]:
            raise ValueError(f"Connection reconciliation failed for {key}")
    departures = next(row for row in actual["dws_flight_roles"] if row["airport_role"] == "departure")
    arrivals = next(row for row in actual["dws_flight_roles"] if row["airport_role"] == "arrival")
    if departures["rows"] != total:
        raise ValueError("Departure DWS total mismatch")
    if departures["delay_samples"] != sum(item["arrival_delay_denominator"] for item in source_counts):
        raise ValueError("DWS arrival-delay denominator differs from source profiling")
    if departures["delayed"] != sum(item["arrival_delay_ge_15"] for item in source_counts):
        raise ValueError("DWS delayed-flight count differs from source profiling")
    missing = sum(row["missing_arrival_date"] for row in actual["monthly_flights"])
    if arrivals["rows"] != total - missing:
        raise ValueError("Arrival DWS total mismatch")
    if sum(row["candidates"] for row in actual["dws_connections"]) != pair_rows:
        raise ValueError("Connection DWS total mismatch")
    violations = connection.execute("""
        SELECT COUNT_BIG(*) FROM dwd.fact_connection c
        JOIN dwd.fact_flight p ON p.flight_key=c.prev_flight_key
        JOIN dwd.fact_flight n ON n.flight_key=c.next_flight_key
        WHERE c.status='passed' AND (p.tail_number IS NULL OR n.tail_number IS NULL OR
          p.tail_number<>n.tail_number OR
          p.dest_airport_key<>n.origin_airport_key OR p.time_status<>'trusted' OR n.time_status<>'trusted' OR
          p.scheduled_arrival_utc IS NULL OR n.scheduled_departure_utc IS NULL OR
          p.actual_arrival_utc IS NULL OR n.actual_departure_utc IS NULL OR
          c.planned_turn_minutes NOT BETWEEN 1 AND 1440 OR c.actual_turn_minutes NOT BETWEEN 1 AND 1440 OR
          DATEDIFF(minute,p.scheduled_arrival_utc,n.scheduled_departure_utc)<>c.planned_turn_minutes OR
          DATEDIFF(minute,p.actual_arrival_utc,n.actual_departure_utc)<>c.actual_turn_minutes)
    """).fetchone()[0]
    if violations:
        raise ValueError(f"Invalid accepted connection rows: {violations}")


def load(server, database, source, months=MONTHS):
    months = tuple(month for month in MONTHS if month in months)
    if not months:
        raise ValueError("Select at least one supported month")
    source = source.resolve()
    mapping = json.loads((source / "data/checks/airport_timezones.json").read_text(encoding="utf-8"))
    zones = {code: ZoneInfo(row["timezone"]) for code, row in mapping["airports"].items()
             if row["status"] == "mapped"}
    connection = ensure_database(server, database)
    batch_id = None
    committed = False
    started = time.perf_counter()
    try:
        inputs = [source / f"data/raw/bts_{month}.zip" for month in MONTHS]
        inputs += [source / f"data/staging/legs_{month}.parquet" for month in MONTHS]
        inputs += [source / "data/staging/pairs_2025-03.parquet",
                   source / "data/checks/airport_timezones.json"]
        snapshot = hashlib.sha256(json.dumps(
            {str(path.relative_to(source)): sha256_file(path) for path in inputs},
            sort_keys=True,
        ).encode("utf-8")).hexdigest()
        previous = connection.execute(
            "SELECT TOP(1) input_sha256 FROM ods.load_batch WHERE status='succeeded' ORDER BY batch_id DESC"
        ).fetchone()
        if months != MONTHS and (previous is None or previous[0] != snapshot):
            raise ValueError(
                "A selective retry requires an unchanged, successfully loaded input snapshot. "
                "Use a full load first when source files or processed data change."
            )
        batch_id = connection.execute(
            "INSERT ods.load_batch(status,source_root,input_sha256) OUTPUT inserted.batch_id VALUES('running',?,?)",
            str(source), snapshot,
        ).fetchone()[0]
        log(f"Batch {batch_id} started")
        before = validation(connection) if connection.execute("SELECT TOP(1) 1 FROM dwd.fact_flight").fetchone() else None
        create_stage(connection, "#flight_stage", FLIGHT_STAGE)
        create_stage(connection, "#pair_stage", PAIR_STAGE)
        connection.autocommit = False
        profiles = stage_flights(connection, source, zones, months)
        pair_rows = stage_pairs(connection, source)
        stage_references(connection, source, mapping, profiles)
        log("Publishing ODS, DWD and DWS in one transaction")
        publish(connection, batch_id)
        after = validation(connection)
        check_reconciliation(connection, source, after, pair_rows)
        same_snapshot = previous is not None and previous[0] == snapshot
        if before is not None and same_snapshot and before != after:
            raise ValueError("Same-snapshot reload changed facts, keys or aggregate fingerprints")
        connection.execute(
            "UPDATE ods.load_batch SET status='succeeded',finished_utc=SYSUTCDATETIME(),"
            "flight_rows=?,connection_rows=? WHERE batch_id=?",
            sum(item["counts"]["rows"] for item in profiles.values()), pair_rows, batch_id,
        )
        connection.commit()
        committed = True
        result = {"batch_id": batch_id, "database": database, "server": server,
                  "loaded_months": months,
                  "elapsed_seconds": round(time.perf_counter() - started, 2),
                  "input_sha256": snapshot,
                  "rerun_matches_previous": before == after if before and same_snapshot else None,
                  "verification": after}
        path = HERE / "results" / f"batch_{batch_id}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        log(f"Committed batch {batch_id}; report {path}")
        return result
    except Exception as error:
        if committed:
            raise RuntimeError(f"Database committed, but result export failed: {error}") from error
        connection.rollback()
        connection.autocommit = True
        if batch_id is not None:
            connection.execute(
                "UPDATE ods.load_batch SET status='failed',finished_utc=SYSUTCDATETIME(),error_message=? WHERE batch_id=?",
                str(error)[:2000], batch_id,
            )
        raise
    finally:
        release_loader(connection)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", default=CFG["server"])
    parser.add_argument("--database", default=CFG["database"])
    parser.add_argument("--source", type=Path, default=Path(CFG["ontime_source"]))
    parser.add_argument("--month", nargs="+", choices=MONTHS,
                        help="Retry selected months of the same already-loaded snapshot")
    args = parser.parse_args()
    load(args.server, args.database, args.source, args.month or MONTHS)
