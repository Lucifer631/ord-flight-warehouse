import sys,unittest,tempfile,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from common import month_bounds,settings,connection_string,digest_rows

class ConfigTests(unittest.TestCase):
    def test_month_boundaries(self):
        self.assertEqual(month_bounds('2024-02'),(20240201,20240301))
        self.assertEqual(month_bounds('2025-12'),(20251201,20260101))
        for bad in ('2025-00','2025-13','2025-3','202503','2025-03;DROP TABLE x'):
            with self.assertRaises(ValueError):month_bounds(bad)
    def test_odbc_escaping(self):
        cs=connection_string({'server':'host;bad=yes}','database':'dev','driver':'ODBC Driver 18 for SQL Server'})
        self.assertIn('SERVER={host;bad=yes}}}',cs)
        self.assertNotIn('TrustServerCertificate=yes',cs)
    def test_fingerprint_multiset(self):
        self.assertEqual(digest_rows([(1,),(2,)]),digest_rows([(2,),(1,)]))
        self.assertNotEqual(digest_rows([(1,),(2,)]),digest_rows([(1,),(1,),(2,)]))

if __name__=='__main__':unittest.main()
