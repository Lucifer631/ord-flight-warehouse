"""Run the actual incremental SQL on isolated temp fixtures with shifted dates."""
import sys,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from common import settings,connect,ROOT,write_json

def verify():
    s=(ROOT/'legacy/ontime/sql/03_publish.sql').read_text(encoding='utf-8-sig')
    capture=s[s.index('SELECT departure_date_key AS date_key INTO #affected_flight_dates'):s.index('SELECT DISTINCT n.departure_date_key AS date_key INTO #affected_connection_dates')]
    refresh=s[s.index('DELETE FROM dws.flight_daily WHERE'):s.index('INSERT #affected_connection_dates(date_key)')]
    capture=capture.replace('dwd.fact_flight','#fixture_flights')
    refresh=refresh.replace('dwd.fact_flight','#fixture_flights').replace('dws.flight_daily','#fixture_daily')
    c=connect(settings())
    try:
        c.execute('''CREATE TABLE #fixture_flights(source_month char(7),departure_date_key int,arrival_date_key int,
          airline_key int,origin_airport_key int,dest_airport_key int,departure_hour tinyint,arrival_hour tinyint,
          is_cancelled bit,is_diverted bit,arr_delay_minutes int,time_status varchar(48));
          INSERT #fixture_flights VALUES('2025-03',20250331,20250401,1,1,2,23,1,0,0,20,'trusted'),
          ('2025-02',20250205,20250205,1,1,2,10,12,0,0,5,'trusted');
          CREATE TABLE #source_stage(source_month char(7)); INSERT #source_stage VALUES('2025-03');
          CREATE TABLE #flight_stage(departure_date date,arrival_date date);
          INSERT #flight_stage VALUES('2025-03-30','2025-04-02');
          SELECT TOP(0) * INTO #fixture_daily FROM dws.flight_daily;''')
        initial=refresh[refresh.index(';WITH'):].replace('WHERE date_key IN(SELECT date_key FROM #affected_flight_dates)','')
        c.execute(initial)
        unaffected=list(c.execute('SELECT * FROM #fixture_daily WHERE date_key=20250205 ORDER BY airport_role'))
        c.execute(capture)
        dates={r[0] for r in c.execute('SELECT date_key FROM #affected_flight_dates')}
        assert dates=={20250330,20250331,20250401,20250402},dates
        c.execute("UPDATE #fixture_flights SET departure_date_key=20250330,arrival_date_key=20250402 WHERE source_month='2025-03'")
        c.execute(refresh)
        assert c.execute('SELECT COUNT(*) FROM #fixture_daily WHERE date_key IN(20250331,20250401)').fetchval()==0,'Vanished old groups remain'
        assert c.execute('SELECT COUNT(*) FROM #fixture_daily WHERE date_key IN(20250330,20250402)').fetchval()==2
        assert unaffected==list(c.execute('SELECT * FROM #fixture_daily WHERE date_key=20250205 ORDER BY airport_role'))
        result={'old_and_new_local_dates_captured':True,'cross_month_arrival_rebuilt':True,'vanished_old_groups_removed':True,'unaffected_february_preserved':True,'uses_actual_production_sql':True}
        write_json(ROOT/'results/daily_boundary_acceptance.json',result);print(json.dumps(result))
    finally:c.close()

if __name__=='__main__':verify()
