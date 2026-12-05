"""Reconstruct gate times in UTC and retain untrusted rows as possible chain blockers."""

import argparse
from collections import Counter, defaultdict
import csv
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
import io
import json
import math
from pathlib import Path
from zipfile import ZipFile
from zoneinfo import ZoneInfo

import pyarrow as pa
import pyarrow.parquet as pq

from profile_bts import valid_hhmm


RAW_FIELDS = (
    "FlightDate", "DOT_ID_Reporting_Airline", "Reporting_Airline",
    "Flight_Number_Reporting_Airline", "Tail_Number", "Origin", "OriginAirportID",
    "Dest", "DestAirportID", "CRSDepTime", "CRSArrTime", "DepTime", "ArrTime",
    "DepDelay", "ArrDelay", "CRSElapsedTime", "ActualElapsedTime", "Cancelled",
    "Diverted", "LateAircraftDelay",
)
UTC_FIELDS = ("scheduled_departure_utc", "scheduled_arrival_utc",
              "actual_departure_utc", "actual_arrival_utc")
ANCHOR_FIELDS = ("blocker_scheduled_departure_utc", "blocker_actual_departure_utc")
RESIDUAL_FIELDS = ("scheduled_arrival_wall_error", "actual_departure_wall_error",
                   "actual_arrival_wall_error", "arrival_delay_error")
SCHEMA = pa.schema([
    ("record_no", pa.int64()), ("source_month", pa.string()),
    *((name, pa.string()) for name in RAW_FIELDS),
    ("time_status", pa.string()), ("max_residual_minutes", pa.int16()),
    *((name, pa.int32()) for name in RESIDUAL_FIELDS),
    *((name, pa.timestamp("s", tz="UTC")) for name in (*UTC_FIELDS, *ANCHOR_FIELDS)),
])


def minute_value(raw):
    try:
        value = float(raw)
    except ValueError:
        return None
    if not math.isfinite(value) or not value.is_integer():
        return None
    return int(value)


def wall_minutes(raw):
    return 0 if raw == "2400" else 60 * int(raw[:2]) + int(raw[2:])


def wall_residual(moment, zone, reported):
    local = moment.astimezone(zone)
    delta = abs(local.hour * 60 + local.minute - wall_minutes(reported))
    return min(delta, 1440 - delta)


@lru_cache(maxsize=131072)
def scheduled_candidates(flight_date, raw_time, origin):
    day = date.fromisoformat(flight_date)
    if raw_time == "2400":
        day += timedelta(days=1)
    local = datetime.combine(day, time()) + timedelta(minutes=wall_minutes(raw_time))
    candidates = set()
    for fold in (0, 1):
        candidate = local.replace(tzinfo=origin, fold=fold).astimezone(timezone.utc)
        if candidate.astimezone(origin).replace(tzinfo=None) == local:
            candidates.add(candidate)
    return tuple(sorted(candidates))


def reconstruct(row, zones, tolerance):
    origin, dest = zones.get(row["Origin"]), zones.get(row["Dest"])
    scheduled = ()
    if origin and valid_hhmm(row["CRSDepTime"]):
        scheduled = scheduled_candidates(row["FlightDate"], row["CRSDepTime"], origin)
    actual_dep = set()
    dep_delay = minute_value(row["DepDelay"])
    if dep_delay is not None and valid_hhmm(row["DepTime"]):
        for anchor in scheduled:
            candidate = anchor + timedelta(minutes=dep_delay)
            if wall_residual(candidate, origin, row["DepTime"]) <= tolerance:
                actual_dep.add(candidate)
    result = dict.fromkeys(UTC_FIELDS)
    result.update(
        blocker_scheduled_departure_utc=scheduled[0] if len(scheduled) == 1 else None,
        blocker_actual_departure_utc=next(iter(actual_dep)) if len(actual_dep) == 1 else None,
        max_residual_minutes=None,
    )
    result.update(dict.fromkeys(RESIDUAL_FIELDS))
    if float(row["Cancelled"]) == 1:
        return {**result, "time_status": "cancelled"}
    if float(row["Diverted"]) == 1:
        return {**result, "time_status": "diverted"}
    if not origin or not dest:
        return {**result, "time_status": "unmapped_airport"}
    clock_fields = ("CRSDepTime", "CRSArrTime", "DepTime", "ArrTime")
    if not all(valid_hhmm(row[field]) for field in clock_fields):
        return {**result, "time_status": "missing_or_invalid_clock"}
    if not scheduled:
        return {**result, "time_status": "nonexistent_scheduled_local_time"}
    arr_delay = minute_value(row["ArrDelay"])
    scheduled_elapsed = minute_value(row["CRSElapsedTime"])
    actual_elapsed = minute_value(row["ActualElapsedTime"])
    values = (dep_delay, arr_delay, scheduled_elapsed, actual_elapsed)
    if None in values or scheduled_elapsed <= 0 or actual_elapsed <= 0:
        return {**result, "time_status": "missing_or_invalid_minutes"}
    matches, attempts = [], []
    for sched_dep in scheduled:
        sched_arr = sched_dep + timedelta(minutes=scheduled_elapsed)
        act_dep = sched_dep + timedelta(minutes=dep_delay)
        act_arr = act_dep + timedelta(minutes=actual_elapsed)
        arr_delta = int((act_arr - sched_arr).total_seconds() / 60)
        errors = (
            wall_residual(sched_arr, dest, row["CRSArrTime"]),
            wall_residual(act_dep, origin, row["DepTime"]),
            wall_residual(act_arr, dest, row["ArrTime"]),
            abs(arr_delta - arr_delay),
        )
        residual = max(errors)
        attempts.append((residual, errors))
        if residual <= tolerance:
            matches.append((residual, errors, (sched_dep, sched_arr, act_dep, act_arr)))
    if len(matches) != 1:
        status = "ambiguous_scheduled_local_time" if matches else "inconsistent_reported_time"
        if len(attempts) == 1:
            result.update(zip(RESIDUAL_FIELDS, attempts[0][1]))
        return {**result, "time_status": status}
    residual, errors, times = matches[0]
    result.update(zip(UTC_FIELDS, times))
    result.update(zip(RESIDUAL_FIELDS, errors))
    return {**result, "time_status": "trusted", "max_residual_minutes": residual}


def example_tags(row, zones):
    if row["time_status"] != "trusted":
        return (row["time_status"],)
    tags = []
    origin, dest = zones[row["Origin"]], zones[row["Dest"]]
    dep = row["actual_departure_utc"].astimezone(origin)
    arr = row["actual_arrival_utc"].astimezone(dest)
    sched_dep = row["scheduled_departure_utc"].astimezone(origin)
    if dep.date() != sched_dep.date():
        tags.append("actual_departure_crosses_local_date")
    if dep.date() != arr.date():
        tags.append("arrival_on_different_local_date")
    if dep.utcoffset() != arr.utcoffset():
        tags.append("different_local_utc_offsets")
    if "2400" in (row["CRSDepTime"], row["CRSArrTime"], row["DepTime"], row["ArrTime"]):
        tags.append("reported_2400")
    earlier = (row["actual_departure_utc"] - timedelta(hours=3)).astimezone(origin)
    if earlier.utcoffset() != dep.utcoffset():
        tags.append("departure_near_offset_transition")
    return tags


def convert(archive, month, zones, output, tolerance):
    statuses, residuals, tags = Counter(), Counter(), Counter()
    status_by_ord = Counter()
    samples = defaultdict(list)
    output.parent.mkdir(parents=True, exist_ok=True)
    staged = output.with_suffix(".parquet.part")
    with ZipFile(archive) as z:
        member, = (name for name in z.namelist() if name.lower().endswith(".csv"))
        with z.open(member) as raw, io.TextIOWrapper(raw, encoding="utf-8-sig",
                                                     newline="") as stream:
            rows = csv.reader(stream)
            header = next(rows)
            indexes = {name: header.index(name) for name in RAW_FIELDS}
            batch = []
            with pq.ParquetWriter(staged, SCHEMA, compression="zstd") as writer:
                for record_no, values in enumerate(rows, 1):
                    row = {name: values[index].strip() for name, index in indexes.items()}
                    if not row["FlightDate"].startswith(month + "-"):
                        raise ValueError(f"Unexpected FlightDate at source record {record_no}")
                    row.update(record_no=record_no, source_month=month)
                    row.update(reconstruct(row, zones, tolerance))
                    status = row["time_status"]
                    statuses[status] += 1
                    ord_leg = "ORD" in (row["Origin"], row["Dest"])
                    if ord_leg:
                        status_by_ord[status] += 1
                    if status == "trusted":
                        residuals[row["max_residual_minutes"]] += 1
                    for tag in example_tags(row, zones):
                        tags[tag] += 1
                        if tag in {"cancelled", "diverted"}:
                            continue
                        if len(samples[tag]) < 3:
                            samples[tag].append(row)
                    batch.append(row)
                    if len(batch) == 25000:
                        writer.write_table(pa.Table.from_pylist(batch, schema=SCHEMA))
                        batch.clear()
                if batch:
                    writer.write_table(pa.Table.from_pylist(batch, schema=SCHEMA))
    staged.replace(output)
    return {
        "source_archive": archive.name, "source_member": member, "month": month,
        "wall_clock_tolerance_minutes": tolerance, "rows": sum(statuses.values()),
        "status": statuses, "ord_status": status_by_ord, "trusted_residuals": residuals,
        "audit_tag_counts": tags, "audit_examples": samples,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--month", required=True)
    parser.add_argument("--mapping", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--tolerance", type=int, default=5, choices=range(6))
    args = parser.parse_args()
    metadata = json.loads(args.mapping.read_text(encoding="utf-8"))
    zones = {code: ZoneInfo(row["timezone"]) for code, row in metadata["airports"].items()
             if row["status"] == "mapped"}
    report = convert(args.archive, args.month, zones, args.output, args.tolerance)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, default=lambda x: x.isoformat()) + "\n",
                           encoding="utf-8")
    print(json.dumps({"month": args.month, "status": report["status"],
                      "trusted_residuals": report["trusted_residuals"]}))
