"""Evaluate adjacent trusted legs while retaining abnormal legs as blockers."""

import argparse
from bisect import bisect_left
from collections import defaultdict
import json
from pathlib import Path

import pandas as pd

from normalize_utc import ANCHOR_FIELDS, UTC_FIELDS


PAIR_FIELDS = ("source_month", "record_no", "FlightDate", "Tail_Number", "Origin",
               "Dest", "OriginAirportID", "DestAirportID", *UTC_FIELDS)
EXAMPLE_FIELDS = (*PAIR_FIELDS, "Reporting_Airline", "Flight_Number_Reporting_Airline",
                  "CRSDepTime", "CRSArrTime", "DepTime", "ArrTime", "DepDelay",
                  "ArrDelay", "Cancelled", "Diverted", "time_status", *ANCHOR_FIELDS)


def blocker_index(rows):
    known = rows[(rows["time_status"] != "trusted") & rows["Tail_Number"].ne("")]
    sorted_anchors = []
    for column in ANCHOR_FIELDS:
        anchors = defaultdict(list)
        positioned = known.dropna(subset=[column]).sort_values(column)
        for idx, tail, ts in positioned[["Tail_Number", column]].itertuples():
            anchors[tail].append((ts.value // 10**9, idx))
        sorted_anchors.append(anchors)
    unknown = (known[known[list(ANCHOR_FIELDS)].isna().all(axis=1)]
               .reset_index().drop_duplicates("Tail_Number").set_index("Tail_Number")
               ["index"].to_dict())
    return sorted_anchors, unknown


def nearest_blocker(positions, begin, end):
    if begin > end:
        return None
    i = bisect_left(positions, (begin.value // 10**9, -1))
    if i < len(positions) and positions[i][0] <= end.value // 10**9:
        return positions[i][1]
    return None


def check_blockers(pairs, rows):
    anchors, unknown = blocker_index(rows)
    columns = ["prev_Tail_Number", "prev_scheduled_departure_utc",
               "next_scheduled_departure_utc", "prev_actual_departure_utc",
               "next_actual_departure_utc"]
    for idx, tail, plan_start, plan_end, act_start, act_end in pairs[columns].itertuples():
        if tail in unknown:
            yield idx, "unpositioned_blocker", unknown[tail]
            continue
        blocker = nearest_blocker(anchors[0].get(tail, ()), plan_start, plan_end)
        if blocker is None:
            blocker = nearest_blocker(anchors[1].get(tail, ()), act_start, act_end)
        if blocker is not None:
            yield idx, "intervening_abnormal_leg", blocker


def counts(pairs):
    statuses = pairs["status"].value_counts().to_dict()
    passed = statuses.get("passed", 0)
    return {"adjacent_pairs": len(pairs), "passed": passed,
            "excluded": len(pairs) - passed, "by_status": statuses}


def serialize_leg(row):
    return {
        key: (None if pd.isna(value) else
              value.isoformat() if isinstance(value, pd.Timestamp) else
              value.item() if hasattr(value, "item") else value)
        for key, value in row[list(EXAMPLE_FIELDS)].items()
    }


def serialize_pair(pair, rows):
    blocker = pair["blocker_index"]
    return {
        "status": pair["status"], "planned_turn_minutes": pair["planned_turn_minutes"],
        "actual_turn_minutes": pair["actual_turn_minutes"],
        "turn_difference_minutes": pair["turn_difference_minutes"],
        "failed_checks": [name for name in CHECKS if pair[f"fails_{name}"]],
        "predecessor": serialize_leg(rows.loc[pair["prev_index"]]),
        "successor": serialize_leg(rows.loc[pair["next_index"]]),
        "blocker": None if pd.isna(blocker) else serialize_leg(rows.loc[blocker]),
    }


CHECKS = ("airport_mismatch", "departure_order_ambiguous", "planned_time_inversion",
          "actual_time_inversion", "gap_too_long", "unpositioned_blocker",
          "intervening_abnormal_leg")


def evaluate(files, month, hub, gap_hours):
    rows = pd.concat([pd.read_parquet(path, columns=list(EXAMPLE_FIELDS)) for path in files],
                     ignore_index=True)
    if rows[["source_month", "record_no"]].duplicated().any():
        raise ValueError("Duplicate source record reference")
    trusted = rows[rows["time_status"].eq("trusted") & rows["Tail_Number"].ne("")]
    ordered = trusted.sort_values(["Tail_Number", "actual_departure_utc", "source_month",
                                   "record_no"], kind="stable").reset_index(names="index")
    tied = ordered.duplicated(["Tail_Number", "actual_departure_utc"], keep=False)
    same_tail = ordered["Tail_Number"].eq(ordered["Tail_Number"].shift(-1))
    relevant = ordered["source_month"].eq(month) | ordered["source_month"].shift(-1).eq(month)
    prev = ordered.loc[same_tail & relevant, ["index", *PAIR_FIELDS]]
    next_ = ordered.loc[prev.index + 1, ["index", *PAIR_FIELDS]].set_axis(prev.index)
    pairs = pd.concat([prev.add_prefix("prev_"), next_.add_prefix("next_")], axis=1)
    pairs["planned_turn_minutes"] = (
        (pairs["next_scheduled_departure_utc"] - pairs["prev_scheduled_arrival_utc"])
        .dt.total_seconds().div(60).astype("int64"))
    pairs["actual_turn_minutes"] = (
        (pairs["next_actual_departure_utc"] - pairs["prev_actual_arrival_utc"])
        .dt.total_seconds().div(60).astype("int64"))
    pairs["turn_difference_minutes"] = pairs["actual_turn_minutes"] - pairs["planned_turn_minutes"]
    pairs["status"] = "passed"
    pairs["blocker_index"] = pd.Series(pd.NA, index=pairs.index, dtype="Int64")
    for condition, reason in (
        (pairs["prev_DestAirportID"].ne(pairs["next_OriginAirportID"]), "airport_mismatch"),
        (tied.loc[prev.index] | tied.shift(-1, fill_value=False).loc[prev.index],
         "departure_order_ambiguous"),
        (pairs["planned_turn_minutes"].le(0), "planned_time_inversion"),
        (pairs["actual_turn_minutes"].le(0), "actual_time_inversion"),
        (pairs[["planned_turn_minutes", "actual_turn_minutes"]].max(axis=1).gt(gap_hours * 60),
         "gap_too_long"),
    ):
        pairs[f"fails_{reason}"] = condition
        pairs.loc[condition & pairs["status"].eq("passed"), "status"] = reason
    pairs["fails_unpositioned_blocker"] = False
    pairs["fails_intervening_abnormal_leg"] = False
    for idx, reason, blocker in check_blockers(pairs, rows):
        pairs.at[idx, f"fails_{reason}"] = True
        if pairs.at[idx, "status"] == "passed":
            pairs.at[idx, "status"] = reason
        pairs.at[idx, "blocker_index"] = blocker

    outgoing = pairs[pairs["prev_source_month"].eq(month)]
    owned = pairs[pairs["next_source_month"].eq(month)]
    target_legs = rows[rows["source_month"].eq(month)]
    target_trusted_with_tail = len(trusted[trusted["source_month"].eq(month)])
    hub_pairs = owned[owned["prev_Dest"].eq(hub) | owned["next_Origin"].eq(hub)]
    cross_in = owned[owned["prev_source_month"].ne(month)]
    cross_out = outgoing[outgoing["next_source_month"].ne(month)]
    passed_hub = hub_pairs[hub_pairs["status"].eq("passed")]
    report = {
        "target_month": month, "hub": hub, "gap_cap_hours": gap_hours,
        "available_months": sorted(rows["source_month"].unique().tolist()),
        "target_rows": len(target_legs),
        "target_rows_missing_tail": int(target_legs["Tail_Number"].eq("").sum()),
        "target_rows_untrusted_time": int(target_legs["time_status"].ne("trusted").sum()),
        "target_trusted_with_tail": target_trusted_with_tail,
        "target_trusted_without_visible_trusted_successor": target_trusted_with_tail - len(outgoing),
        "target_predecessor_pairs_with_ambiguous_order":
            int(outgoing["fails_departure_order_ambiguous"].sum()),
        "coverage_by_target_predecessor":
            counts(outgoing[~outgoing["fails_departure_order_ambiguous"]]),
        "pairs_owned_by_target_successor": counts(owned),
        "hub_involvement_owned_by_target_successor": counts(hub_pairs),
        "cross_month_into_target": counts(cross_in),
        "cross_month_out_of_target": counts(cross_out),
        "passed_by_source_month_pair": {
            f"{prev}->{next_}": int(size) for (prev, next_), size in
            pairs[pairs["status"].eq("passed")]
            .groupby(["prev_source_month", "next_source_month"]).size().items()
        },
        "hub_passed_turn_minutes": {
            column: {f"p{int(q * 100)}": float(passed_hub[column].quantile(q))
                     for q in (0.1, 0.5, 0.9)}
            for column in ("planned_turn_minutes", "actual_turn_minutes", "turn_difference_minutes")
        } if len(passed_hub) else {},
        "examples": {},
    }
    examples = {
        "hub_passed": passed_hub,
        "hub_blocked_by_visible_abnormal_leg":
            hub_pairs[hub_pairs["status"].eq("intervening_abnormal_leg")],
        "hub_excluded_airport_mismatch": hub_pairs[hub_pairs["status"].eq("airport_mismatch")],
        "hub_excluded_other": hub_pairs[hub_pairs["status"].ne("passed")],
        "cross_month_into_target_passed": cross_in[cross_in["status"].eq("passed")],
        "cross_month_out_of_target_passed": cross_out[cross_out["status"].eq("passed")],
    }
    for name, group in examples.items():
        if name.startswith("cross_month"):
            group = group[group["prev_Dest"].eq(hub) | group["next_Origin"].eq(hub)]
        report["examples"][name] = [serialize_pair(row, rows) for _, row in group.head(2).iterrows()]
    assert (pairs["status"].eq("passed").sum() ==
            pairs.loc[pairs["status"].eq("passed"), "prev_index"].nunique())
    assert (pairs["status"].eq("passed").sum() ==
            pairs.loc[pairs["status"].eq("passed"), "next_index"].nunique())
    pairs["blocker_source_month"] = pairs["blocker_index"].map(rows["source_month"])
    pairs["blocker_record_no"] = pairs["blocker_index"].map(rows["record_no"]).astype("Int64")
    return pairs.drop(columns=["prev_index", "next_index", "blocker_index"]), report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--legs", type=Path, nargs="+", required=True)
    parser.add_argument("--month", required=True)
    parser.add_argument("--hub", default="ORD")
    parser.add_argument("--gap-hours", type=int, default=24)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    if args.gap_hours <= 0:
        parser.error("--gap-hours must be positive")
    pairs, report = evaluate(args.legs, args.month, args.hub, args.gap_hours)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    staged = args.output.with_suffix(".parquet.part")
    pairs.to_parquet(staged, index=False, compression="zstd")
    staged.replace(args.output)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, indent=2, default=lambda x: x.item()) + "\n",
                           encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "examples"}, indent=2))
