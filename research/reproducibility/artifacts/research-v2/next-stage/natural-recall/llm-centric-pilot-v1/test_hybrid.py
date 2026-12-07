import unittest,copy
from hybrid import *
from test_cpu import fixture,req,cond
class Test(unittest.TestCase):
    def setUp(self):
        self.base=fixture()
        self.events=list(self.base.engine.events.values())
        self.e=self.base.engine.events["b"]
        self.a={"atom":"a1","role":"target","kind":"cue","value":"吃牛肉麵","source":"吃牛肉麵","certainty":"asserted"}
        self.atoms={atomkey(self.a):{"id":"p1","atom":self.a}}
    def judge(self,**kw):
        j=dict(atom_id="p1",event_id="b",state="supported",field="notes",quote="我吃牛肉麵",reason="原文")
        return Judgment(**(j|kw))
    def test_verbatim(self):
        cache,rejected=checked_judgments(Evidence(judgments=[self.judge()]),self.atoms,[self.e])
        self.assertEqual(len(cache),1);self.assertFalse(rejected)
    def test_fabricated(self):
        cache,rejected=checked_judgments(Evidence(judgments=[self.judge(quote="我喝紅茶")]),self.atoms,[self.e])
        self.assertFalse(cache);self.assertEqual(len(rejected),1)
    def test_cross_owner(self):
        cache,rejected=checked_judgments(Evidence(judgments=[self.judge(event_id="x")]),self.atoms,[self.e])
        self.assertFalse(cache);self.assertEqual(len(rejected),1)
    def test_unknown_atom(self):
        cache,rejected=checked_judgments(Evidence(judgments=[self.judge(atom_id="p999")]),self.atoms,[self.e])
        self.assertFalse(cache);self.assertEqual(len(rejected),1)
    def test_duplicate(self):
        cache,rejected=checked_judgments(Evidence(judgments=[self.judge(),self.judge()]),self.atoms,[self.e])
        self.assertEqual(len(cache),1);self.assertEqual(len(rejected),1)
    def test_role_binding(self):
        a={**self.a,"role":"anchor"}
        self.assertNotEqual(atomkey(a),atomkey(self.a))
    def test_stale(self):
        cache,_=checked_judgments(Evidence(judgments=[self.judge()]),self.atoms,[self.e])
        x=next(iter(cache.values()));self.assertEqual(x["version"],1)
        self.assertNotEqual(x["source_hash"],hashlib.sha256("更新".encode()).hexdigest())
    def test_direct_bad_quote(self):
        x=Direct(status="supported_proposal",event_ids=["b"],answer="牛肉麵",sources=[Fact(event_id="b",field="notes",quote="不存在")])
        self.assertEqual(checked_direct(x,[self.e])["status"],"invalid_evidence")
    def test_direct_missing_source(self):
        x=Direct(status="supported_proposal",event_ids=["b"],answer="牛肉麵",sources=[])
        self.assertEqual(checked_direct(x,[self.e])["status"],"invalid_evidence")
    def test_direct_clarify(self):
        x=Direct(status="needs_clarification",event_ids=[],answer="請補充日期",sources=[])
        self.assertEqual(checked_direct(x,[self.e])["status"],"needs_clarification")
    def test_no_numeric_atom(self):
        a=cond("price",70,source="七十元")
        self.assertFalse(collect([{"requests":[req(conditions=[a])]}]))
if __name__=="__main__":unittest.main(verbosity=2)
