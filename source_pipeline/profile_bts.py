"""Profile one official BTS monthly archive without extracting its CSV."""

import argparse
from collections import Counter
import csv
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile


TIME_FIELDS = ("CRSDepTime", "CRSArrTime", "DepTime", "ArrTime")
UTC_FIELDS = (*TIME_FIELDS, "DepDelay", "ArrDelay", "CRSElapsedTime",
              "ActualElapsedTime")
KEY_FIELDS = ("FlightDate", "DOT_ID_Reporting_Airline",
              "Flight_Number_Reporting_Airline", "OriginAirportID",
              "DestAirportID", "CRSDepTime")
REQUIRED = tuple(dict.fromkeys((*KEY_FIELDS, *UTC_FIELDS, "Tail_Number", "Origin",
                               "Dest", "Cancelled", "Diverted", "ArrDel15",
                               "LateAircraftDelay")))


def valid_hhmm(value):
    return (len(value) == 4 and value.isascii() and value.isdigit()
            and (value == "2400" or
                 (int(value[:2]) < 24 and int(value[2:]) < 60)))


def profile(archive, month):
    stats = Counter()
    missing = Counter()
    normal_missing = Counter()
    invalid_times = Counter()
    midnight = Counter()
    daily = Counter()
    airports = set()
    carriers = set()
    keys = set()
    duplicate_examples = []
    with ZipFile(archive) as z:
        members = [name for name in z.namelist() if name.lower().endswith(".csv")]
        if len(members) != 1:
            raise ValueError(f"Expected one CSV in BTS archive, got: {members}")
        with z.open(members[0]) as raw, io.TextIOWrapper(raw, encoding="utf-8-sig",
                                                        newline="") as stream:
            rows = csv.reader(stream)
            header = next(rows)
            absent = set(REQUIRED) - set(header)
            if absent:
                raise ValueError(f"Missing source columns: {sorted(absent)}")
            index = {name: header.index(name) for name in REQUIRED}
            for record_no, row in enumerate(rows, 1):
                if len(row) != len(header):
                    raise ValueError(f"Unexpected column count at record {record_no}")
                v = {name: row[pos].strip() for name, pos in index.items()}
                date = v["FlightDate"]
                if not date.startswith(month + "-"):
                    raise ValueError(f"FlightDate outside {month}: {date!r}")
                daily[date] += 1
                stats["rows"] += 1
                for code in (v["Origin"], v["Dest"]):
                    if code:
                        airports.add(code)
                if v["DOT_ID_Reporting_Airline"]:
                    carriers.add(v["DOT_ID_Reporting_Airline"])
                stats["ord_inbound"] += v["Dest"] == "ORD"
                stats["ord_outbound"] += v["Origin"] == "ORD"
                stats["ord_either_end"] += "ORD" in (v["Origin"], v["Dest"])
                empty = [name for name, value in v.items() if not value]
                missing.update(empty)
                key = tuple(v[name] for name in KEY_FIELDS)
                if not all(key):
                    stats["provisional_key_incomplete"] += 1
                elif key in keys:
                    stats["provisional_key_repeat_rows"] += 1
                    if len(duplicate_examples) < 5:
                        duplicate_examples.append({"record_no": record_no, "key": key})
                else:
                    keys.add(key)
                invalid = []
                for name in TIME_FIELDS:
                    value = v[name]
                    if value == "2400":
                        midnight[name] += 1
                    elif value and not valid_hhmm(value):
                        invalid_times[name] += 1
                        invalid.append(name)
                if v["Cancelled"] not in ("0.00", "1.00", "0", "1", "0.0", "1.0"):
                    raise ValueError(f"Unexpected cancellation flag at {record_no}")
                if v["Diverted"] not in ("0.00", "1.00", "0", "1", "0.0", "1.0"):
                    raise ValueError(f"Unexpected diversion flag at {record_no}")
                cancelled = float(v["Cancelled"]) == 1
                diverted = float(v["Diverted"]) == 1
                stats["cancelled"] += cancelled
                stats["diverted"] += diverted
                if cancelled or diverted:
                    stats["excluded_cancelled_or_diverted"] += 1
                    continue
                stats["non_cancelled_non_diverted"] += 1
                normal_missing.update(empty)
                if v["ArrDelay"]:
                    delay = float(v["ArrDelay"])
                    stats["arrival_delay_denominator"] += 1
                    stats["arrival_delay_ge_15"] += delay >= 15
                    stats["arrival_delay_eq_15"] += delay == 15
                    if v["ArrDel15"]:
                        stats["arrdel15_disagreements"] += (delay >= 15) != (
                            float(v["ArrDel15"]) == 1)
                if not v["Tail_Number"]:
                    stats["excluded_missing_tail"] += 1
                elif any(not v[name] for name in (*UTC_FIELDS, "Origin", "Dest")):
                    stats["excluded_missing_time_inputs_or_airport"] += 1
                elif invalid:
                    stats["excluded_invalid_hhmm"] += 1
                else:
                    stats["passes_initial_input_screen"] += 1
    partition = ("excluded_cancelled_or_diverted", "excluded_missing_tail",
                 "excluded_missing_time_inputs_or_airport", "excluded_invalid_hhmm",
                 "passes_initial_input_screen")
    assert stats["rows"] == sum(stats[key] for key in partition)
    with archive.open("rb") as source:
        sha256 = hashlib.file_digest(source, "sha256").hexdigest()
    return {
        "source_archive": archive.name, "archive_bytes": archive.stat().st_size,
        "sha256": sha256, "source_member": members[0], "month": month,
        "source_columns": len([name for name in header if name]),
        "distinct_airport_codes": len(airports), "airport_codes": sorted(airports),
        "distinct_reporting_carrier_ids": len(carriers),
        "counts": {**{key: stats[key] for key in partition}, **stats},
        "missing_all": {name: missing[name] for name in REQUIRED},
        "missing_non_cancelled_non_diverted":
            {name: normal_missing[name] for name in REQUIRED},
        "invalid_hhmm_nonmissing": {name: invalid_times[name] for name in TIME_FIELDS},
        "hhmm_2400": {name: midnight[name] for name in TIME_FIELDS},
        "rows_by_flight_date": dict(sorted(daily.items())),
        "provisional_key_fields": KEY_FIELDS,
        "provisional_key_repeat_examples": duplicate_examples,
        "scope": "Input screening only; no airport time zone mapping, UTC reconstruction, or pairing.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--month", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = profile(args.archive, args.month)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n",
                           encoding="utf-8")
    print(json.dumps(result["counts"], indent=2))
