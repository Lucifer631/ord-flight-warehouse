"""Verify a full reload and an intentional failure before publication commits."""

import argparse
import json
from pathlib import Path

import load_warehouse as warehouse


class ExpectedRollback(RuntimeError):
    pass


def verify(server, database, source, months=warehouse.MONTHS):
    repeated = warehouse.load(server, database, source, months)
    if repeated["rerun_matches_previous"] is not True:
        raise AssertionError("Run a successful initial load before verifying the same snapshot")
    warehouse.log("Reload matched. Starting intentional pre-commit failure test.")
    original_publish = warehouse.publish

    def fail_after_publish(connection, batch_id):
        original_publish(connection, batch_id)
        raise ExpectedRollback("INTENTIONAL_ROLLBACK_CHECK after ODS/DWD/DWS publication")

    warehouse.publish = fail_after_publish
    try:
        try:
            warehouse.load(server, database, source, months)
        except ExpectedRollback:
            pass
        else:
            raise AssertionError("Expected the injected publication error")
    finally:
        warehouse.publish = original_publish

    connection = warehouse.ensure_database(server, database)
    try:
        after = warehouse.validation(connection)
        failed = warehouse.query_rows(connection, """
            SELECT TOP(1) batch_id,status,error_message
            FROM ods.load_batch ORDER BY batch_id DESC
        """)[0]
        if after != repeated["verification"]:
            raise AssertionError("Data or key fingerprints changed after rollback")
        if failed["status"] != "failed" or "INTENTIONAL_ROLLBACK_CHECK" not in failed["error_message"]:
            raise AssertionError("Injected failure was not recorded correctly")
        persisted_failed_rows = {
            table: connection.execute(
                f"SELECT COUNT_BIG(*) FROM {table} WHERE batch_id=?", failed["batch_id"]
            ).fetchone()[0]
            for table in ("ods.flight_raw", "ods.connection_result",
                          "dwd.fact_flight", "dwd.fact_connection")
        }
        if any(persisted_failed_rows.values()):
            raise AssertionError("Failed publication left committed business rows")
        disabled = connection.execute("""
            SELECT COUNT(*) FROM sys.foreign_keys WHERE is_disabled=1 OR is_not_trusted=1
        """).fetchone()[0]
        if disabled:
            raise AssertionError("A foreign key is disabled or untrusted")
    finally:
        warehouse.release_loader(connection)
    result = {
        "successful_reload_batch": repeated["batch_id"],
        "tested_months": months,
        "same_snapshot_rerun_matches": True,
        "intentional_failure_batch": failed["batch_id"],
        "failure_message": failed["error_message"],
        "rollback_restored_all_fingerprints": True,
        "persisted_business_rows_for_failed_batch": persisted_failed_rows,
        "foreign_keys_enabled_and_trusted": True,
        "verification": after,
    }
    path = warehouse.HERE / "results/reload_and_rollback.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    warehouse.log(f"Verified reload and rollback; report {path}")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", default=warehouse.CFG['server'])
    parser.add_argument("--database", default=warehouse.CFG['database'])
    parser.add_argument("--source", type=Path, default=Path(warehouse.CFG['ontime_source']))
    parser.add_argument("--month", nargs="+", choices=warehouse.MONTHS)
    args = parser.parse_args()
    verify(args.server, args.database, args.source, args.month or warehouse.MONTHS)
