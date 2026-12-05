"""Install the base ORD reporting objects in a newly initialized warehouse."""
from common import ROOT, connect, guard, lock, script, settings


if __name__ == '__main__':
    with connect(settings(), autocommit=False) as database:
        guard(database)
        lock(database)
        script(database, ROOT / 'sql/bootstrap_report_schema.sql')
        database.commit()
    print('ORD base reporting schema ready.')
