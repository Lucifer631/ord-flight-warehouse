"""Generate the review queues from a committed set of report months."""

import json
from contextlib import closing

from common import ROOT, connect, guard, lock, settings, write_json


def sync_reviews(connection, publication_id):
    version, flights, issues = connection.execute(
        'EXEC app.sync_ord_reviews @publication_id=?', publication_id
    ).fetchone()
    return {'publication_id': publication_id, 'rule_version': version,
            'flight_cases': flights, 'recurring_cases': issues}


def replay_published_reviews():
    """Bootstrap or recheck an existing report publication without republishing facts."""
    with closing(connect(settings(), autocommit=False)) as connection:
        guard(connection)
        lock(connection)
        publication_id = connection.execute('SELECT MAX(id) FROM ods.collab_refresh').fetchval()
        if publication_id is None:
            raise RuntimeError('Publish at least one month before generating reviews')
        result = sync_reviews(connection, publication_id)
        connection.commit()
    write_json(ROOT / 'results' / 'review_publication.json', result)
    return result


if __name__ == '__main__':
    print(json.dumps(replay_published_reviews(), ensure_ascii=False))
