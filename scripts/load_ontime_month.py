"""Append one prepared On-Time source month without replacing historical flights."""

import argparse
import csv
import hashlib
import json
import sys
import tempfile
from pathlib import Path
from zoneinfo import ZoneInfo

from common import ROOT, connect, guard, month_bounds, settings, write_json

sys.path.insert(0, str(ROOT / 'legacy/ontime'))
from load_warehouse import (
    FLIGHT_STAGE, RAW_FIELDS, create_stage, ensure_database, log, publish, release_loader,
    sha256_file, stage_flights, stage_references,
)


def stage_local_flights(connection, source, zones, month):
    """Verify original records in Python, then bulk-load the checked local staging file."""
    with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='', suffix='.csv',
                                     prefix='verified_flights_', dir=source / 'data/staging',
                                     delete=False) as stream:
        path = Path(stream.name)
        writer = csv.writer(stream, lineterminator='\n')

        def write_chunk(_connection, _table, _fields, values):
            writer.writerows(values)

        def bulk_load(target):
            stream.close()
            sql_path = str(path).replace("'", "''")
            target.execute(f"BULK INSERT #flight_stage FROM N'{sql_path}' WITH "
                           "(FORMAT='CSV',CODEPAGE='65001',ROWTERMINATOR='0x0a',KEEPNULLS,TABLOCK,MAXERRORS=0)")
            empty = ' OR '.join(f'[{field}] IS NULL' for field in RAW_FIELDS)
            restore = ','.join(f"[{field}]=COALESCE([{field}],'')" for field in RAW_FIELDS)
            target.execute(f'UPDATE #flight_stage SET {restore} WHERE {empty}')

        try:
            return stage_flights(connection, source, zones, (month,), write_chunk, bulk_load)
        finally:
            stream.close()
            path.unlink(missing_ok=True)


def load_month(month, mapping_path):
    month_bounds(month)
    cfg = settings()
    source = Path(cfg['ontime_source']).resolve()
    archive = source / 'data/raw' / f'bts_{month}.zip'
    legs = source / 'data/staging' / f'legs_{month}.parquet'
    profile_path = source / 'data/checks' / f'bts_{month}.json'
    profile = json.loads(profile_path.read_text(encoding='utf-8'))
    hashes = {path.name: sha256_file(path) for path in (archive, legs, profile_path, mapping_path)}
    if hashes[archive.name] != profile['sha256']:
        raise ValueError('Archive differs from its profiling report')
    snapshot = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode()).hexdigest()
    expected = profile['counts']['rows']
    mapping = json.loads(mapping_path.read_text(encoding='utf-8'))
    zones = {code: ZoneInfo(row['timezone']) for code, row in mapping['airports'].items()
             if row['status'] == 'mapped'}

    with connect(cfg) as checked:
        guard(checked)
    connection = ensure_database(cfg['server'], cfg['database'])
    batch_id = None
    committed = False
    try:
        already_loaded = connection.execute(
            'SELECT COUNT_BIG(*) FROM dwd.fact_flight WHERE source_month=?', month,
        ).fetchval()
        if already_loaded:
            matching = connection.execute('''SELECT COUNT_BIG(*) FROM dwd.fact_flight f
                JOIN ods.load_batch b ON b.batch_id=f.batch_id
                WHERE f.source_month=? AND b.input_sha256=? AND b.status='succeeded' ''',
                month, snapshot).fetchval()
            if matching == already_loaded == expected:
                print(f'{month}: {expected:,} rows already loaded from the same snapshot')
                return
            raise ValueError(f'{month} is already loaded from a different snapshot')
        batch_id = connection.execute('''INSERT ods.load_batch(status,source_root,input_sha256)
            OUTPUT inserted.batch_id VALUES('running',?,?)''', str(source), snapshot).fetchval()
        create_stage(connection, '#flight_stage', FLIGHT_STAGE)
        connection.autocommit = False
        if cfg['server'] in ('.', '(local)', 'localhost'):
            profiles = stage_local_flights(connection, source, zones, month)
        else:
            profiles = stage_flights(connection, source, zones, (month,))
        # Use exactly the mapping used by the UTC cleaner to document the dimension source.
        stage_references(connection, source, mapping, profiles, mapping_path=mapping_path)
        connection.execute("EXEC sys.sp_set_session_context @key=N'flight_append_only',@value=1")
        log(f'Publishing {month} flight facts in one transaction')
        publish(connection, batch_id)
        for table in ('ods.flight_raw', 'dwd.fact_flight'):
            actual = connection.execute(f'SELECT COUNT_BIG(*) FROM {table} WHERE source_month=? AND batch_id=?',
                                        month, batch_id).fetchval()
            if actual != expected:
                raise ValueError(f'{table}: expected {expected} rows, found {actual}')
        connection.execute('''UPDATE ods.load_batch SET status='succeeded',finished_utc=SYSUTCDATETIME(),
            flight_rows=?,connection_rows=0 WHERE batch_id=?''', expected, batch_id)
        connection.commit()
        committed = True
        result = {'status': 'succeeded', 'month': month, 'batch_id': batch_id,
                  'flight_rows': expected, 'inputs': hashes}
        write_json(ROOT / 'results' / f'ontime_append_{month}.json', result)
        print(json.dumps(result), flush=True)
    except Exception as error:
        if not committed:
            connection.rollback()
            connection.autocommit = True
            if batch_id is not None:
                connection.execute('''UPDATE ods.load_batch SET status='failed',finished_utc=SYSUTCDATETIME(),
                    error_message=? WHERE batch_id=?''', str(error)[:2000], batch_id)
        raise
    finally:
        release_loader(connection)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--month', required=True)
    parser.add_argument('--mapping', required=True, type=Path)
    args = parser.parse_args()
    load_month(args.month, args.mapping.resolve())
