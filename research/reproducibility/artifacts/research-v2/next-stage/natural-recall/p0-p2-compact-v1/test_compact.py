import unittest,copy
from compact import *
from test_cpu import fixture
from test_simple import response,part
from simple import Check
from evaluate import tri,event_coverage
class TestCompact(unittest.TestCase):
    def setUp(self):
        self.engine=fixture().engine
        self.es=[e for e in self.engine.events.values() if e["owner_id"]=="A"]
        self.src=ShortSources(self.es,self.engine.trips)
    def sid(self,e,field="notes"):
        return next(k for k,v in self.src.refs.items() if v["event"]==e and v["field"]==field)
    def make(self,b=None,**kw):
        return Compact(**(dict(action="answer",response=b or response(part(answer="牛肉麵",target_source_ids=[self.sid("b")])),ordinals=[],alternatives=[],refutation=None,gap=None)|kw))
    def run_obj(self,o,q="午餐"):return decide(o,q,self.src,self.engine,"A")
    def datecheck(self,e="b",span="5 月 17 日",value="05-17"):
        return Check(kind="date",event_id=e,reference_id="",value=value,query_span=span)
    def test_dates(self):
        q="2025 年 5 月 17 日，六月二日"
        for x in dates(q):self.assertEqual(q[x["start"]:x["end"]],x["span"])
        self.assertEqual([x["value"] for x in dates(q)],["2025-05-17","06-02"])
    def test_invalid_date(self):self.assertFalse(dates("二 月 三十一 日"))
    def test_ordinal_forms(self):self.assertEqual(ordinals("第三個停留點，第 2 站"),[("第三個停留點",3),("第 2 站",2)])
    def test_shared_pool(self):
        es=copy.deepcopy(self.es);es[-1]["date"]="2025-05-18";r=[e["id"] for e in es]
        self.assertEqual(shared_pools("5 月 18 日",r,es,[],2)[1][0],"f")
    def test_direct(self):self.assertEqual(self.run_obj(self.make())["status"],"supported_proposal")
    def test_unknown_source(self):
        o=self.make();o.response.parts[0].target_source_ids=["S999"]
        self.assertNotEqual(self.run_obj(o)["status"],"supported_proposal")
    def test_stale_version(self):
        o=self.make();self.engine.events["b"]["version"]+=1
        self.assertNotEqual(self.run_obj(o)["status"],"supported_proposal")
    def test_foreign_owner(self):self.assertNotEqual(decide(self.make(),"午餐",self.src,self.engine,"B")["status"],"supported_proposal")
    def test_date_requires_check(self):self.assertNotEqual(self.run_obj(self.make(),"5 月 17 日午餐")["status"],"supported_proposal")
    def test_date_valid(self):
        o=self.make();o.response.parts[0].checks=[self.datecheck()]
        self.assertEqual(self.run_obj(o,"5 月 17 日午餐")["status"],"supported_proposal")
    def test_date_mismatch(self):
        o=self.make();o.response.parts[0].checks=[self.datecheck(span="5 月 18 日")]
        self.assertNotEqual(self.run_obj(o,"5 月 18 日午餐")["status"],"supported_proposal")
    def test_money_requires_check(self):self.assertNotEqual(self.run_obj(self.make(),"花了七十元")["status"],"supported_proposal")
    def test_relation_wrong_direction(self):
        o=self.make();p=o.response.parts[0];p.context_source_ids=[self.sid("a")]
        p.checks=[Check(kind="before",event_id="b",reference_id="a",value="",query_span="之後")]
        self.assertNotEqual(self.run_obj(o,"逛攤位之後")["status"],"supported_proposal")
    def test_adjacent_missing_check(self):self.assertNotEqual(self.run_obj(self.make(),"下一站")["status"],"supported_proposal")
    def ordinal(self):
        b=response(part(answer="泡湯",target_source_ids=[self.sid("d")],context_source_ids=[self.sid("a")]))
        return self.make(b,ordinals=[Ordinal(query_span="第三個停留點",reference_id="a",event_id="d",count=3,include_reference=False,direction="after")])
    def test_ordinal_valid(self):self.assertEqual(self.run_obj(self.ordinal(),"第三個停留點")["ids"],["d"])
    def test_ordinal_target_mismatch(self):
        o=self.ordinal();p=o.response.parts[0];p.target_source_ids=[self.sid("c")];p.context_source_ids.append(self.sid("d"))
        self.assertNotEqual(self.run_obj(o,"第三個停留點")["status"],"supported_proposal")
    def test_ordinal_missing_edge(self):
        o=self.ordinal();self.engine.edges.remove(("b","c"))
        self.assertNotEqual(self.run_obj(o,"第三個停留點")["status"],"supported_proposal")
    def test_ordinal_path_not_in_packet(self):
        o=self.ordinal()
        # Keep original short IDs for a/d by using a source subset with remapped citations.
        src=ShortSources([self.engine.events[x] for x in ("a","d")],self.engine.trips)
        p=o.response.parts[0];p.target_source_ids=[next(k for k,v in src.refs.items() if v["event"]=="d" and v["field"]=="notes")]
        p.context_source_ids=[next(k for k,v in src.refs.items() if v["event"]=="a" and v["field"]=="notes")]
        self.assertNotEqual(decide(o,"第三個停留點",src,self.engine,"A")["status"],"supported_proposal")
    def correction(self,full=True):
        ids=[self.sid(e["id"],"city") for e in self.es] if full else [self.sid("b","city")]
        b=response(part(answer="彰化，不是高雄。",target_source_ids=ids,checks=[self.datecheck()]),collection_scope="day",scope_value="05-17")
        return self.make(b,action="correct_premise",refutation=Refutation(query_span="高雄",field="city",asserted_value="高雄",actual_value="彰化",source_ids=ids))
    def test_correction_closed(self):self.assertEqual(self.run_obj(self.correction(),"5 月 17 日是在高雄嗎")["action"],"correct_premise")
    def test_correction_partial_block(self):self.assertNotEqual(self.run_obj(self.correction(False),"5 月 17 日是在高雄嗎")["status"],"supported_proposal")
    def test_correction_wrong_answer(self):
        o=self.correction();o.response.parts[0].answer="高雄"
        self.assertNotEqual(self.run_obj(o,"5 月 17 日是在高雄嗎")["status"],"supported_proposal")
    def gap(self):
        ids=[k for k,v in self.src.refs.items() if v["event"]=="b" and v["field"]=="notes"]
        return self.make(response(status="missing_fact"),action="missing_fact",gap=Gap(query_span="顏色",source_ids=ids))
    def test_gap(self):
        r=self.run_obj(self.gap(),"椅子的顏色");self.assertEqual(r["status"],"missing_fact");self.assertEqual(r["public"]["reviewed_event_ids"],["b"]);self.assertFalse(r["ids"])
    def test_gap_incomplete(self):
        o=self.gap();o.gap.source_ids=[self.sid("b","place_name")]
        self.assertNotEqual(self.run_obj(o,"顏色")["status"],"missing_fact")
    def test_conditional(self):
        ans=self.make().response
        o=self.make(response(status="needs_clarification"),action="conditional",alternatives=[Branch(assumption="若是這次",response=ans,ordinals=[])])
        r=self.run_obj(o);self.assertEqual(r["status"],"needs_clarification");self.assertEqual(len(r["public"]["conditional_options"]),1);self.assertFalse(r["ids"])
    def test_conditional_invalid_option(self):
        o=self.make(response(status="needs_clarification"),action="conditional",alternatives=[Branch(assumption="若是這次",response=self.make().response,ordinals=[])])
        o.alternatives[0].response.parts[0].target_source_ids=["S999"]
        r=self.run_obj(o);self.assertNotIn("conditional_options",r["public"])
    def test_scope_unclosed(self):
        self.src=ShortSources([self.engine.events["b"]],self.engine.trips)
        o=self.make();o.response.collection_scope="owner"
        self.assertNotEqual(self.run_obj(o)["status"],"supported_proposal")
    def test_sts(self):
        self.assertEqual(tri(1,1,1),1);self.assertEqual(tri(0,None,1),0);self.assertIsNone(tri(1,None,1))
    def test_alternative_coverage(self):
        self.assertEqual(event_coverage([["a","b"],["c","d"]],["c","d"]),1)
        self.assertEqual(event_coverage([["a","b"],["c","d"]],["a","c"]),.5)
if __name__=="__main__":unittest.main(verbosity=2)
