import unittest
from adaptive import *
from test_cpu import fixture
from test_simple import response,part
class Test(unittest.TestCase):
    def setUp(self):
        self.engine=fixture().engine
        self.es=[e for e in self.engine.events.values() if e["owner_id"]=="A"]
        self.src=ShortSources(self.es,self.engine.trips)
    def test_date(self):
        self.assertEqual([d["value"] for d in literal_dates("二〇二五年六月二日、5月17日")],["2025-06-02","05-17"])
    def test_invalid_date(self):self.assertFalse(literal_dates("2月31日"))
    def test_year_unknown(self):self.assertEqual(literal_dates("六月十七日")[0]["value"],"06-17")
    def test_scope(self):
        es=copy.deepcopy(self.es);ranked=[x["id"] for x in es]
        es[-1]["date"]="2024-06-02"
        r,a,s=pools("六月二日",ranked,es,[],3)
        self.assertIn(es[-1]["id"],a);self.assertNotIn(es[-1]["id"],r)
    def test_no_scope(self):
        r,a,s=pools("想起午餐",[x["id"] for x in self.es],self.es,[],3);self.assertEqual(r,a)
    def test_short_sources(self):
        self.assertTrue(all(re.fullmatch("S[0-9]+",k) for k in self.src.refs))
        self.assertTrue(any(x["field"]=="trip_name" for x in self.src.refs.values()))
        self.assertIsNone(self.src.resolve(["S999"]))
    def test_stale_trip(self):
        self.engine.trips[self.es[0]["trip_id"]]["name"]="updated"
        self.assertIsNone(self.src.resolve(["S001"]))
    def test_date_coverage(self):
        q="6月2日";s={"dates":literal_dates(q)};p=public_packet(q,self.src,self.es,s)
        self.assertEqual(p["date_coverage"][0]["records"],p["date_coverage"][0]["provided"])
    def test_number(self):self.assertEqual(number("七十"),70)
    def test_missing_literal(self):
        sid=next(k for k,v in self.src.refs.items() if v["event"]=="b" and v["field"]=="notes")
        r=check_response(response(part(target_source_ids=[sid])),"花了七十元",self.src,self.engine,"A")
        self.assertEqual(r["status"],"needs_clarification")
    def test_false_amount(self):
        self.assertNotEqual(number("八十"),number("七十"))
if __name__=="__main__":unittest.main(verbosity=2)
