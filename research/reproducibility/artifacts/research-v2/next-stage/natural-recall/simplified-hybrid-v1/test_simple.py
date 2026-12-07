import unittest
from simple import *
from test_cpu import fixture
def part(**kw):
    return AnswerPart(**(dict(answer="午餐",target_source_ids=["b.n1"],context_source_ids=[],checks=[])|kw))
def response(*p,**kw):
    return Response(**(dict(status="supported_proposal",parts=list(p),collection_scope="none",scope_value="",clarification="")|kw))
class Test(unittest.TestCase):
    def setUp(self):
        self.p=fixture();self.engine=self.p.engine
        self.es=[e for e in self.engine.events.values() if e["owner_id"]=="A"]
        self.src=Sources(self.es);self.q="逛完後花了七十元"
    def test_source(self):
        self.assertEqual(checked(response(part()),self.q,self.src,self.engine,"A")["ids"],["b"])
    def test_invalid_source(self):
        self.assertEqual(checked(response(part(target_source_ids=["x.n1"])),self.q,self.src,self.engine,"A")["status"],"invalid_evidence")
    def test_wrong_owner(self):
        self.assertEqual(checked(response(part()),self.q,self.src,self.engine,"B")["status"],"invalid_evidence")
    def test_after(self):
        c=Check(kind="after",event_id="b",reference_id="a",value="",query_span="逛完後")
        self.assertEqual(checked(response(part(context_source_ids=["a.n1"],checks=[c])),self.q,self.src,self.engine,"A")["status"],"supported_proposal")
    def test_wrong_order(self):
        c=Check(kind="before",event_id="b",reference_id="a",value="",query_span="逛完後")
        self.assertEqual(checked(response(part(context_source_ids=["a.n1"],checks=[c])),self.q,self.src,self.engine,"A")["status"],"invalid_evidence")
    def test_missing_ref(self):
        c=Check(kind="after",event_id="b",reference_id="a",value="",query_span="逛完後")
        self.assertEqual(checked(response(part(checks=[c])),self.q,self.src,self.engine,"A")["status"],"invalid_evidence")
    def test_price(self):
        c=Check(kind="price",event_id="b",reference_id="",value="70",query_span="花了七十元")
        self.assertEqual(checked(response(part(checks=[c])),self.q,self.src,self.engine,"A")["status"],"supported_proposal")
        c.value="80";self.assertEqual(checked(response(part(checks=[c])),self.q,self.src,self.engine,"A")["status"],"invalid_evidence")
    def test_scope_gap(self):
        src=Sources([self.engine.events["b"]])
        r=checked(response(part(),collection_scope="owner"),self.q,src,self.engine,"A")
        self.assertEqual(r["status"],"needs_clarification")
    def test_strict_graph(self):
        self.engine.edges.remove(("a","b"))
        self.assertIsNone(path_strict(self.engine,self.engine.events["a"],self.engine.events["b"]))
    def test_equal_pool(self):
        r,g,reach=make_pools(["a","d","c","b","f"],self.es,self.engine.edges,n=3,seeds=1,hops=2)
        self.assertEqual(r,["a","d","c"]);self.assertEqual(g,["a","b","c"])
    def test_missing_graph_edge(self):
        r,g,reach=make_pools(["a","d","c","b","f"],self.es,{("b","c")},n=3,seeds=1,hops=2)
        self.assertEqual(g,r)
if __name__=="__main__":unittest.main(verbosity=2)
