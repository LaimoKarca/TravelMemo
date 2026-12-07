import unittest,copy
from contract_v2 import *
from test_cpu import fixture,req,cond
from hybrid import Evidence,checked_judgments
class Test(unittest.TestCase):
    def setUp(self):
        self.base=fixture();self.events=[e for e in self.base.engine.events.values() if e["owner_id"]=="A"]
        self.src=Sources(self.events);self.q="吃牛肉麵"
        self.p={"requests":[req(target=["吃牛肉麵"])]}
        self.n,self.r,self.a,self.rev=prepare_plans([self.p])
    def response(self,matches=None,not_recorded=None,projections=None,issues=None):
        return Grounding(groups=[AtomGroup(atom_id="p1",matches=matches or [],not_recorded_event_ids=not_recorded or [])],projections=projections or [],coverage_issues=issues or [])
    def match(self,**kw):return Match(**(dict(event_id="b",state="supported",source_ids=["b.n1"],reason="原文")|kw))
    def check(self,obj):return accept(obj,self.q,self.r,self.a,self.src,self.base.engine)
    def test_unique_id(self):
        p=packet(self.q,self.r,self.a,self.src)
        self.assertEqual(p["atoms"][0]["atom_id"],"p1");self.assertNotIn("atom",p["atoms"][0])
    def test_source_exact(self):
        x=self.src.resolve(["b.n1"])[0];e=self.src.events["b"]
        self.assertEqual(e["notes"][x["start"]:x["end"]],x["quote"])
    def test_stale(self):
        self.src.events["b"]["notes"]="changed";self.assertIsNone(self.src.resolve(["b.n1"]))
    def test_wrong_id(self):
        e,p,i,r=self.check(self.response([self.match(source_ids=["b.nonexistent"])]));self.assertFalse(e);self.assertEqual(len(r),1)
    def test_wrong_event(self):
        e,p,i,r=self.check(self.response([self.match(source_ids=["a.n1"])]));self.assertFalse(e)
    def test_duplicate(self):
        e,p,i,r=self.check(self.response([self.match(),self.match()]));self.assertFalse(e)
    def test_unknown_absence(self):
        e,p,i,r=self.check(self.response());self.assertFalse(e)
    def test_no_absence_on_single(self):
        e,p,i,r=self.check(self.response(not_recorded=["b"]));self.assertFalse(e)
    def test_projection_no_category(self):
        p=Projection(request_id="i1r1",event_id="b",field="event_details",source_ids=["b.category"])
        e,v,i,r=self.check(self.response(projections=[p]));self.assertFalse(v)
    def test_projection_valid(self):
        p=Projection(request_id="i1r1",event_id="b",field="event_details",source_ids=["b.n1"])
        e,v,i,r=self.check(self.response(projections=[p]));self.assertIn(("i1r1","b","event_details"),v)
    def test_scope_path(self):
        self.assertTrue(valid_context(self.src.refs["a.n1"],self.src.events["b"],self.base.engine))
        self.assertFalse(valid_context(self.src.refs["a.n1"],self.src.events["f"],self.base.engine))
    def test_scope_cross_owner(self):
        self.assertFalse(valid_context(self.src.refs["a.n1"],self.base.engine.events["x"],self.base.engine))
    def test_multivisit_alias(self):
        r=req("MULTI_VISIT",intent="list",answer_unit="event_set",quantifier="all",visit_count=2,conditions=[cond("date","05-17",op="partial",binding="visit_1"),cond("date","05-17",op="next_day",binding="visit_2")])
        p,c=normalize({"requests":[r]});self.assertEqual(r["intent"],"list");self.assertEqual(p["requests"][0]["intent"],"compare");self.assertEqual(p["requests"][0]["conditions"][1]["field"],"relative_date");self.assertIsNotNone(compile_r(p["requests"][0])[0])
    def test_direct_derived_ids(self):
        p=Part(answer="午餐",target_source_ids=["b.n1"],context_source_ids=["a.n1"])
        o=DirectV2(status="supported_proposal",parts=[p],clarification="")
        self.assertEqual(direct_checked(o,self.src)["ids"],["b"])
    def test_direct_two_parts(self):
        o=DirectV2(status="supported_proposal",parts=[Part(answer="午餐",target_source_ids=["b.n1"],context_source_ids=[]),Part(answer="散步",target_source_ids=["c.n1"],context_source_ids=[])],clarification="")
        self.assertEqual(direct_checked(o,self.src)["ids"],["b","c"])
    def test_prior_invalid_not_repaired(self):
        from hybrid import load,lines
        calls=lines(PRIOR/"calls.jsonl")
        old=next(x for x in calls if x["label"]=="Q002/L1")
        corpus=load(B/"formal-v1/corpus20.json")
        ids={e["id"] for e in old["input"]["events"]}
        events=[e for e in corpus["events"] if e["id"] in ids]
        atoms={str(i):a for i,a in enumerate(old["input"]["atoms"])}
        cache,rej=checked_judgments(Evidence(**old["output"]),atoms,events)
        self.assertEqual(len(cache),0);self.assertEqual(len(rej),3)
    def test_not_recorded_explicit(self):
        p={"requests":[req(target=["吃牛肉麵"],intent="list",answer_unit="event_set",quantifier="all")]}
        n,r,a,rv=prepare_plans([p])
        e,v,i,reject=accept(self.response(not_recorded=["c"]),self.q,r,a,self.src,self.base.engine)
        self.assertEqual(e[("p1","c")]["state"],"not_recorded")
        self.assertNotIn(("p1","d"),e)
if __name__=="__main__":unittest.main(verbosity=2)
