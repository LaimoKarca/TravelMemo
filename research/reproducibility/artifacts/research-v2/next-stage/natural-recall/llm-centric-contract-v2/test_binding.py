import unittest
from binding_replay import BoundHybrid
from test_cpu import fixture,cond
class BindingTests(unittest.TestCase):
    def setUp(self):
        base=fixture()
        self.p=BoundHybrid({"events":list(base.engine.events.values()),"trips":list(base.engine.trips.values()),"edges":[{"from_id":a,"to_id":b} for a,b in base.engine.edges]},base.rank,{},{},{},{},{})
        self.e=self.p.engine.events["b"]
        self.a={**cond("date",self.e["date"],binding="visit_1"),"atom":"a1","kind":"condition"}
    def test_bound_date(self):
        self.p.active_op="MULTI_VISIT"
        self.assertEqual(self.p.evaluate(self.e,[self.a],"target")["state"],"supported")
    def test_wrong_date(self):
        self.p.active_op="MULTI_VISIT"
        self.assertEqual(self.p.evaluate(self.e,[{**self.a,"value":"1900-01-01"}],"target")["state"],"contradicted")
    def test_outside_visit_not_unbound(self):
        self.p.active_op="NONE"
        self.assertEqual(self.p.evaluate(self.e,[self.a],"target")["state"],"unknown")
    def test_unresolved_relative_not_unbound(self):
        self.p.active_op="MULTI_VISIT"
        self.assertEqual(self.p.evaluate(self.e,[{**self.a,"field":"relative_date","op":"next_day","binding":"visit_2"}],"target")["state"],"unknown")
if __name__=="__main__":unittest.main(verbosity=2)
