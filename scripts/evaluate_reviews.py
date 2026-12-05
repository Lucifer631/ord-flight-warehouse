"""Compare both queue policies at the same daily capacity on published ORD data."""

import argparse
import csv
import json
import random
from collections import defaultdict
from contextlib import closing
from statistics import mean

from common import ROOT, connect, guard, month_bounds, settings, write_json

QUERY = """
WITH base AS (
  SELECT c.DateKey,c.PairID,c.PrevFlight,c.NextFlight,c.PrevRoute,c.NextRoute,c.TurnDifference,
         c.PrevSourceMonth,c.PrevRecordNo,c.NextSourceMonth,c.NextRecordNo,
         DATEDIFF(MINUTE,c.NextScheduledDepartureUTC,c.NextActualDepartureUTC) AS departure_delay,
         DATEDIFF(MINUTE,c.PrevScheduledArrivalUTC,c.PrevActualArrivalUTC) AS arrival_delay
  FROM ads.ord_v3_connections c
  WHERE c.DateKey>=? AND c.DateKey<? AND c.Status='passed' AND c.PrevDestination='ORD' AND c.NextOrigin='ORD'
), baseline AS (
  SELECT *,ROW_NUMBER() OVER(PARTITION BY DateKey ORDER BY departure_delay DESC,PairID) AS departure_rank
  FROM base
)
SELECT b.*,CONVERT(bit,CASE WHEN b.departure_rank<=r.daily_priority_limit THEN 1 ELSE 0 END) AS baseline,
       CONVERT(bit,CASE WHEN w.case_id IS NOT NULL THEN 1 ELSE 0 END) AS workbench
FROM baseline b
CROSS JOIN app.review_rule r
LEFT JOIN app.review_case w ON w.rule_version=r.rule_version AND w.case_kind='flight'
 AND w.subject_key=b.PairID AND w.is_priority=1 AND w.current_evidence=1
WHERE r.is_active=1 AND (b.departure_rank<=r.daily_priority_limit OR w.case_id IS NOT NULL)
ORDER BY b.DateKey,b.PairID
"""


def evaluate(month):
    start, end = month_bounds(month)
    with closing(connect(settings())) as connection:
        guard(connection)
        rule, limit = connection.execute('SELECT rule_version,daily_priority_limit FROM app.review_rule WHERE is_active=1').fetchone()
        c = connection.execute(QUERY, start, end)
        columns = [column[0] for column in c.description]
        rows = [dict(zip(columns, r)) for r in c]
    if not rows:
        raise ValueError(f'No published review evidence for {month}')

    strategies = {}
    for strategy in ('baseline', 'workbench'):
        selection = [r for r in rows if r[strategy]]
        strategies[strategy] = {
            'selected': len(selection),
            'operating_days': len({r['DateKey'] for r in selection}),
            'mean_turn_difference_minutes': round(mean(r['TurnDifference'] for r in selection), 2),
            'arrival_within_15_and_departure_delay_60': sum(
                r['arrival_delay'] <= 15 and r['departure_delay'] >= 60 for r in selection
            ),
            'source_references_present': sum(all(r[k] for k in (
                'PrevSourceMonth', 'PrevRecordNo', 'NextSourceMonth', 'NextRecordNo')) for r in selection),
        }
    result = {'month': month, 'rule': rule, 'max_per_day_per_strategy': limit,
              'strategies': strategies, 'overlap': sum(r['baseline'] and r['workbench'] for r in rows),
              'method': 'retrospective descriptive comparison on published data',
              'human_assessment_completed': False}

    buckets = defaultdict(list)
    for row in rows:
        buckets[(row['baseline'], row['workbench'])].append(row)
    rng = random.Random(int(month.replace('-', '')))
    blind = [row for bucket in buckets.values() for row in rng.sample(bucket, min(10, len(bucket)))]
    rng.shuffle(blind)
    output = ROOT / 'results'
    output.mkdir(exist_ok=True)
    with (output / f'review_blind_{month}.csv').open('w', encoding='utf-8-sig', newline='') as file:
        writer = csv.writer(file)
        writer.writerow(('案例编号', '运营日', '衔接编号', '前序航班', '前序航线', '后序航班', '后序航线', '前序到港延误',
                         '后序出港延误', '过站偏差', '前序来源月', '前序记录', '后序来源月', '后序记录',
                         '是否有明确核查价值', '拟核查材料', '耗时秒', '备注'))
        for index, row in enumerate(blind, 1):
            writer.writerow((index, *(row[k] for k in ('DateKey', 'PairID', 'PrevFlight', 'PrevRoute', 'NextFlight',
                             'NextRoute', 'arrival_delay', 'departure_delay', 'TurnDifference', 'PrevSourceMonth',
                             'PrevRecordNo', 'NextSourceMonth', 'NextRecordNo')), '', '', '', ''))
    write_json(output / f'review_blind_key_{month}.json', [
        {'case': index, 'pair_id': row['PairID'], 'baseline': row['baseline'], 'workbench': row['workbench']}
        for index, row in enumerate(blind, 1)
    ])
    result['blind_cases_prepared'] = len(blind)
    write_json(output / f'review_comparison_{month}.json', result)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--month', required=True)
    print(json.dumps(evaluate(parser.parse_args().month), ensure_ascii=False, indent=2))
