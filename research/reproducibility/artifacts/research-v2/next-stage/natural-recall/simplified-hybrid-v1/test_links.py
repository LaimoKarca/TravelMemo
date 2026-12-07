import unittest
from replay_links import *
from test_simple import part,response
from test_cpu import fixture
class Test(unittest.TestCase):
    def setUp(self):
        self.engine=fixture().engine
        self.src=Sources([e for e in self.engine.events.values() if e["owner_id"]=="A"])
        self.c=Check(kind="after",event_id="b",reference_id="a",value="",query_span="之後")
    def test_link_existing(self):
        x=response(part(target_source_ids=["a.n1"]),part(checks=[self.c]))
        y,links=link_parts(x,self.src)
        self.assertEqual(len(links),1);self.assertEqual(y.parts[1].context_source_ids,["a.n1"])
        self.assertFalse(x.parts[1].context_source_ids)
        self.assertEqual(checked(y,"之後",self.src,self.engine,"A")["status"],"supported_proposal")
    def test_never_invent_reference(self):
        x=response(part(checks=[self.c]));y,links=link_parts(x,self.src)
        self.assertFalse(links);self.assertEqual(checked(y,"之後",self.src,self.engine,"A")["status"],"invalid_evidence")
    def test_no_repair_bad_id(self):
        x=response(part(target_source_ids=["a.fake"]),part(checks=[self.c]));y,links=link_parts(x,self.src)
        self.assertFalse(links);self.assertEqual(checked(y,"之後",self.src,self.engine,"A")["status"],"invalid_evidence")
if __name__=="__main__":unittest.main(verbosity=2)
