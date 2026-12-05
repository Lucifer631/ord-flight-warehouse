"""Build a provenance-preserving airport-to-IANA time-zone reference."""

import argparse
from collections import defaultdict
import csv
from datetime import datetime
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from tzfpy import get_tz


OURAIRPORTS_URL = "https://ourairports.com/data/airports.csv"
OPENFLIGHTS_URL = "https://raw.githubusercontent.com/jpatokal/openflights/master/data/airports.dat"
DOMESTIC_COUNTRIES = {"US", "PR", "VI", "GU", "MP", "AS", "UM"}
OPENFLIGHTS_COUNTRIES = {
    "United States", "Puerto Rico", "Virgin Islands", "Guam",
    "Northern Mariana Islands", "American Samoa",
}


def offsets(zone):
    tz = ZoneInfo(zone)
    return tuple(datetime(2025, month, day, 12, tzinfo=tz).utcoffset()
                 for month, day in ((2, 1), (3, 8), (3, 9), (4, 30)))


def sha256(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def build(codes, airports_csv, openflights_dat):
    ourairports = defaultdict(list)
    with airports_csv.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            if (row["iata_code"] in codes and row["iso_country"] in DOMESTIC_COUNTRIES
                    and row["type"] != "closed"):
                ourairports[row["iata_code"]].append(row)

    openflights = defaultdict(list)
    with openflights_dat.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.reader(handle):
            if row[4] in codes and row[3] in OPENFLIGHTS_COUNTRIES and row[11] != "\\N":
                openflights[row[4]].append(row)

    mappings = {}
    for code in sorted(codes):
        candidates = ourairports[code]
        references = openflights[code]
        if len(candidates) > 1:
            icaos = {ref[5] for ref in references if ref[5] != "\\N"}
            same_icao = [row for row in candidates if row["ident"] in icaos]
            if len(same_icao) != 1:
                mappings[code] = {"status": "ambiguous_airport",
                                  "candidate_ids": [row["ident"] for row in candidates]}
                continue
            candidates = same_icao
        lookup = None
        if candidates:
            row = candidates[0]
            lat, lon = float(row["latitude_deg"]), float(row["longitude_deg"])
            zone = get_tz(lon, lat)
            lookup = {"airport_name": row["name"], "airport_id": row["ident"],
                      "country": row["iso_country"], "region": row["iso_region"],
                      "latitude": lat, "longitude": lon}
            if zone and not zone.startswith("Etc/GMT"):
                reference_zones = sorted({r[11] for r in references})
                chosen_offsets = offsets(zone)
                mappings[code] = {**lookup, "status": "mapped", "timezone": zone,
                                  "method": "ourairports_coordinates_tzfpy",
                                  "openflights_reference_zones": reference_zones,
                                  "reference_offset_disagrees": bool(reference_zones) and
                                  not any(offsets(ref) == chosen_offsets for ref in reference_zones)}
                continue
        if len(references) == 1:
            ref = references[0]
            ZoneInfo(ref[11])
            mappings[code] = {"status": "mapped", "timezone": ref[11],
                              "airport_name": ref[1], "airport_id": ref[5],
                              "latitude": float(ref[6]), "longitude": float(ref[7]),
                              "method": "openflights_iana_fallback",
                              "openflights_reference_zones": [ref[11]]}
        else:
            mappings[code] = {**(lookup or {}), "status": "unmapped",
                              "reason": "no_unique_supported_timezone"}
    return {
        "sources": {
            "ourairports": {"url": OURAIRPORTS_URL, "sha256": sha256(airports_csv)},
            "openflights": {"url": OPENFLIGHTS_URL, "sha256": sha256(openflights_dat)},
            "tzfpy": {"url": "https://github.com/ringsaturn/tzfpy", "version": version("tzfpy")},
            "tzdata": version("tzdata"),
        },
        "airports": mappings,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profiles", type=Path, nargs="+", required=True)
    parser.add_argument("--ourairports", type=Path, required=True)
    parser.add_argument("--openflights", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    codes = set()
    for path in args.profiles:
        codes.update(json.loads(path.read_text(encoding="utf-8"))["airport_codes"])
    result = build(codes, args.ourairports, args.openflights)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                           encoding="utf-8")
    missing = {code: row for code, row in result["airports"].items() if row["status"] != "mapped"}
    print(json.dumps({"codes": len(codes), "mapped": len(codes) - len(missing),
                      "unresolved": missing}, ensure_ascii=True, indent=2))
