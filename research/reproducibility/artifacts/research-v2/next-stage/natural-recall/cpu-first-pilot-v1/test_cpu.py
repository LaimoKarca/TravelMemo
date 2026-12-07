import unittest,copy
from cpu_executor import *
def e(i,pos,notes,day="2025-05-17",time="08:00",owner="A",trip="T"):
    return dict(id=i,owner_id=owner,trip_id=trip,position=pos,notes=notes,date=day,time=time,place_name=i,place_id=i,category="景點",city="彰化",version=1)
def cond(field,value,role="target",op="eq",source=None,**kw):
    return dict(field=field,value=value,role=role,op=op,source=source or str(value),certainty="asserted")|kw
def req(op="NONE",target=None,anchor=None,conditions=None,**kw):
    return dict(intent="identify",answer_unit="event",projection=["event_details"],relation={"operator":op,"scope":"unspecified"},quantifier="unspecified",target=target or [],anchor=anchor or [],conditions=conditions or [])|kw
def fixture():
    es=[e("a",0,"我逛攤位。"),e("b",1,"我吃牛肉麵，花費七十元。"),e("c",2,"我午後散步。"),e("d",3,"我泡湯。"),e("f",4,"我坐著吹風。"),e("x",0,"我吃牛肉麵。",owner="B",trip="U")]
    corpus={"events":es,"trips":[dict(id="T",owner_id="A",name="彰化旅程",version=1,start_date="2025-05-17"),dict(id="U",owner_id="B",name="另一旅程",version=1,start_date="2025-05-17")],"edges":[dict(from_id=a["id"],to_id=b["id"]) for a,b in zip(es[:5],es[1:5])]}
    return Pilot(corpus,lambda owner,query,rows:[x["id"] for x in rows])
class Test(unittest.TestCase):
    def test_same_expense(self):
        a,l=make_atoms(req(target=["花了七十元"],conditions=[cond("price",70,source="七十元")]))
        self.assertEqual(len(a),1);self.assertEqual(a[0]["also_cue"],["花了七十元"])
    def test_expense_after_other_cue(self):
        a,l=make_atoms(req(target=["喝紅茶","花了七十元"],conditions=[cond("price",70,source="七十元")]))
        self.assertEqual(len(a),2)
    def test_different_role(self):
        a,l=make_atoms(req(target=["花了七十元"],conditions=[cond("price",70,role="anchor",source="七十元")]))
        self.assertEqual(len(a),2)
    def test_different_amount(self):
        a,l=make_atoms(req(target=["花了八十元"],conditions=[cond("price",70,source="七十元")]))
        self.assertEqual(len(a),2)
    def test_per_item(self):
        a,l=make_atoms(req(target=["每杯七十元"],conditions=[cond("price",70,source="七十元")]))
        self.assertEqual(len(a),2)
    def test_index_attribution(self):
        self.assertFalse(index_event(e("a",0,"我替同事花了七十元。"))["expenses"])
    def test_index_negation(self):
        self.assertFalse(index_event(e("a",0,"我沒有花了七十元。"))["expenses"])
    def test_index_source(self):
        x=e("a",0,"我點紅茶，花費七十元。");idx=index_event(x)
        p=idx["expenses"][0];self.assertEqual(x["notes"][p["start"]:p["end"]],p["quote"]);self.assertEqual(p["value"],70)
    def test_direct_owner(self):
        p=fixture();r=p.execute("A",{"requests":[req(target=["吃牛肉麵"])]})
        self.assertEqual(r["ids"],["b"]);self.assertNotIn("x",r["ids"])
    def test_compound(self):
        p=fixture();r1=req("NEXT",anchor=["逛攤位"],target=["吃牛肉麵"]);r2=req("NEXT",target=["午後散步"],anchor_ref="request_1_target")
        self.assertEqual(p.execute("A",{"requests":[r1,r2]})["ids"],["b","c"])
    def test_dependency_fail_closed(self):
        p=fixture();r1=req(target=["未出現的詞"]);r2=req("NEXT",target=["午後散步"],anchor_ref="request_1_target")
        self.assertNotEqual(p.execute("A",{"requests":[r1,r2]})["status"],"supported_proposal")
    def test_set_unknown_not_false(self):
        p=fixture();r=req(target=["午後散步"],answer_unit="event_set",intent="list",quantifier="all")
        self.assertEqual(p.execute("A",{"requests":[r]})["status"],"needs_clarification")
    def test_set_complete_metadata(self):
        p=fixture();r=req(conditions=[cond("date","2025-05-17",role="scope")],answer_unit="event_set",intent="list",quantifier="all")
        self.assertEqual(len(p.execute("A",{"requests":[r]})["ids"]),5)
    def test_verify_tentative(self):
        p=fixture();r=req(target=["吃牛肉麵"],conditions=[cond("city","彰化",certainty="tentative")],intent="verify",projection=["premise_consistency"])
        self.assertEqual(p.execute("A",{"requests":[r]})["status"],"supported_proposal")
    def test_graded_unknown(self):
        p=fixture();r=req(conditions=[cond("experience","很舒服",op="graded")])
        self.assertNotEqual(p.execute("A",{"requests":[r]})["status"],"supported_proposal")
    def test_multivisit_binding_compiles(self):
        r=req("MULTI_VISIT",intent="compare",answer_unit="event_set",quantifier="all",visit_count=2,conditions=[cond("date","05-17",op="partial",binding="visit_1"),cond("relative_date","05-17",op="next_day",binding="visit_2")])
        self.assertIsNotNone(compile_r(r)[0])
    def test_reverse_requires_evidence(self):
        p=fixture();r=req("AFTER",target=["泡湯"],related_event=["坐著吹風"],relation_subject="target",visit_count=2,projection=["visit_identity"])
        self.assertNotEqual(p.execute("A",{"requests":[r]})["status"],"supported_proposal")
if __name__=="__main__":unittest.main(verbosity=2)
