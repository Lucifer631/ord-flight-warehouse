"""Relink a restored database to verified local copies of its raw ZIP files."""

import hashlib
from pathlib import Path

from common import connect, guard, lock, settings


def relink():
    cfg = settings()
    sources = (
        ('ods.source_file', 'sha256', 'bts_', Path(cfg['ontime_source'])),
        ('ods.t100_source_file', 'archive_sha256', 't100_domestic_segment_', Path(cfg['t100_source'])),
    )
    with connect(cfg, autocommit=False) as connection:
        guard(connection)
        lock(connection)
        for table, hash_column, prefix, data_root in sources:
            for key, month, stored_hash, old_path in connection.execute(
                f'SELECT source_file_key,source_month,{hash_column},archive_path FROM {table}'
            ).fetchall():
                local_file = data_root / 'data/raw' / f'{prefix}{month}.zip'
                with local_file.open('rb') as stream:
                    if hashlib.file_digest(stream, 'sha256').hexdigest() != stored_hash:
                        raise ValueError(f'Archive checksum mismatch: {local_file}')
                if str(local_file) != old_path:
                    connection.execute(f'UPDATE {table} SET archive_path=? WHERE source_file_key=?',
                                       str(local_file), key)
                    print(f'Linked {table} {month}')
        connection.commit()


if __name__ == '__main__':
    relink()
