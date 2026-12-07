import unittest, sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent.parents[4]))
from typed_executor import Engine,canonical,tri_and,tri_or,condition
def ev(id,pos,place,notes,day="2025-04-02",owner="A",trip="T",city="彰化"):
    return dict(id=id,position=pos,place_name=place,notes=notes,owner_id=owner,trip_id=trip,date=day,time="13:00",category="景點",city=city,version=1,place_id=id)
def r(op="AFTER",anchor=None,target=None,cond=None,**kw):
    return dict(intent="identify",answer_unit="place",projection=["place_name"],anchor=anchor or [],target=target or [],end_anchor=[],related_event=[],background=[],relation=dict(operator=op,scope="unspecified"),quantifier="unspecified",conditions=cond or [])|kw
def c(field,value,op="eq",role="target"):return dict(field=field,value=value,op=op,role=role,source=str(value),certainty="asserted")
def fixture(missing_edge=False):
    a=ev("a",0,"甲車站","我從甲車站出發。")
    b=ev("b",1,"乙茶館","我喝了紅茶。花了70元。")
    z=ev("z",2,"丙茶館","我喝了綠茶。花了90元。")
    d=ev("d",3,"丁公園","散步。",day="2025-04-03")
    x=ev("x",0,"外帳號","我喝了紅茶。花了70元。",owner="B",trip="U")
    corpus=dict(events=[a,b,z,d,x],trips=[dict(id="T",owner_id="A",name="彰化旅程",version=1,start_date="2025-04-02"),dict(id="U",owner_id="B",name="其他",version=1,start_date="2025-04-02")],edges=[dict(from_id=i,to_id=j) for i,j in [("a","b"),("b","z"),("z","d")] if not(missing_edge and i=="a")])
    return Engine(corpus,lambda owner,text,rows:[e["id"] for e in rows])
class Tests(unittest.TestCase):
    def test_tri(self):
        self.assertIsNone(tri_and([True,None]));self.assertEqual(tri_and([False,None]),False);self.assertEqual(tri_or([None,True]),True)
    def test_direct_scope(self):
        e=fixture();v=e.run_request("A",r("NONE",cond=[c("date","04-03","partial")]),[])
        self.assertEqual(v["ids"],["d"]);self.assertNotIn("x",v["candidates"])
    def test_next(self):
        v=fixture().run_request("A",r("NEXT",["甲車站"]),[]);self.assertEqual(v["ids"],["b"]);self.assertEqual(v["paths"][0]["source"],"NEXT")
    def test_redundant_exclusion(self):
        v=fixture().run_request("A",r("NEXT",["甲車站"],exclude_same_event=True),[])
        self.assertEqual(v["ids"],["b"])
    def test_previous(self):
        v=fixture().run_request("A",r("PREVIOUS",["丙茶館"]),[]);self.assertEqual(v["ids"],["b"])
    def test_between(self):
        v=fixture().run_request("A",r("BETWEEN",["甲車站"],end_anchor=["丁公園"],intent="list",answer_unit="event_set",quantifier="all",projection=["event_details"]),[])
        self.assertEqual(v["ids"],["b","z"]);self.assertEqual(v["paths"][0]["end"]["ids"],["b","z","d"])
    def test_price_and_drink(self):
        e=fixture();v=e.run_request("A",r("AFTER",["甲車站"],cond=[c("drink","紅茶","semantic"),c("price",70),c("date","04-02","partial")]),[])
        self.assertEqual(v["ids"],["b"])
        self.assertTrue(any(t["condition"]["field"]=="price" and t["state"] is True for t in v["evidence"] if "condition" in t))
    def test_or(self):
        e=fixture();v=e.run_request("A",r("AFTER",["甲車站"],cond=[c("price",[70,90],"any_of"),c("date","04-02","partial")],intent="list",answer_unit="event_set",quantifier="all",projection=["event_details"]),[])
        self.assertEqual(v["ids"],["b","z"])
    def test_unknown(self):
        v=fixture().run_request("A",r("NEXT",["甲車站"],cond=[c("price",80)]),[]);self.assertNotEqual(v["status"],"answered")
        v=fixture().run_request("A",r("NEXT",["甲車站"],cond=[c("seat_color","藍色")]),[]);self.assertEqual(v["status"],"insufficient_evidence")
    def test_projection(self):
        v=fixture().run_request("A",r("NEXT",["甲車站"],projection=["price","drink"],intent="attribute",answer_unit="event"),[])
        self.assertEqual(v["status"],"answered");self.assertIn("70",v["projections"]["b"]["price"])
    def test_missing_fact(self):
        v=fixture().run_request("A",r("NEXT",["甲車站"],projection=["volume"],intent="attribute",answer_unit="event"),[])
        self.assertEqual(v["status"],"missing_fact");self.assertEqual(v["located"],["b"])
    def test_missing_edge(self):
        v=fixture(True).run_request("A",r("NEXT",["甲車站"]),[]);self.assertEqual(v["paths"][0]["source"],"position")
    def test_cross_owner(self):
        e=fixture();self.assertIsNone(e.path(e.events["a"],e.events["x"]))
    def test_compound(self):
        v=fixture().execute("A",[{"requests":[r("NEXT",["甲車站"]),r("NEXT",anchor_ref="request_1_target")]}]);self.assertEqual(v["ids"],["b","z"])
    def test_ambiguity(self):
        v=fixture().execute("A",[{"requests":[r("NEXT",["甲車站"])]},{"requests":[r("NTH_AFTER",["甲車站"],ordinal=2,quantifier="nth")]}]);self.assertEqual(v["status"],"needs_clarification")
    def test_first_not_next(self):
        e=fixture();v=e.run_request("A",r("AFTER",["甲車站"],cond=[c("price",90),c("date","04-02","partial")],quantifier="first"),[]);self.assertEqual(v["ids"],["z"])
    def test_canonical(self):
        p={"requests":[r("NONE",cond=[c("date","4月2日"),c("cost","70元")])]}
        q=canonical(p)["requests"][0];self.assertEqual(q["conditions"][0]["op"],"partial");self.assertEqual(q["conditions"][0]["value"],"04-02");self.assertEqual(q["conditions"][1]["value"],70);self.assertEqual(p["requests"][0]["conditions"][0]["value"],"4月2日")
    def test_negated_fact(self):
        e=fixture().events["b"].copy();e["notes"]="我沒有喝紅茶。"
        self.assertIsNone(condition(e,{},c("drink","紅茶","semantic"))[0])
if __name__=="__main__":unittest.main(verbosity=2)
