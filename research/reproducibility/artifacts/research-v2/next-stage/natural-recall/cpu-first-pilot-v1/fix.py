from pathlib import Path
import shutil
H=Path(__file__).resolve().parent
for f in ("cpu_executor.py","test_cpu.py","results.json","unscored.json","summary.json"):
    shutil.copy2(H/f,H/("initial-"+f))
p=H/"cpu_executor.py";s=p.read_text(encoding="utf-8")
s=s.replace('a["field"]=="price"','a.get("field")=="price"')
s=s.replace('"__bad__" if False else bb','bb')
# reverse count is a real constraint, not silently ignored
s=s.replace('outputs=[]\n        for a in anchors:', 'outputs=[]\n        if reverse and r.get("visit_count") and (len(anchors)!=r["visit_count"] or not full or any(t["state"]==UNK for _,t in ar)):\n            return result("needs_clarification",trace=trace,reason="visit count not established")\n        for a in anchors:')
# verify only supported explicit claim; do not synthesize unrelated projections
s=s.replace('if r["intent"]=="compare" and op!="MULTI_VISIT":','if r["intent"]=="verify" and (op!="NONE" or r["projection"]!=["premise_consistency"] or not r["conditions"]):return None,"unsupported verification shape"\n    if r["intent"]=="compare" and op!="MULTI_VISIT":')
# Direct searches must contain a real target/scope predicate.
s=s.replace('atoms,log=make_atoms(r)\n    return', 'atoms,log=make_atoms(r)\n    if op=="NONE" and not any(a["role"] in {"target","scope"} for a in atoms):return None,"no direct query predicate"\n    return')
p.write_text(s,encoding="utf-8")
p=H/"test_cpu.py";s=p.read_text(encoding="utf-8").replace('certainty="asserted",**kw)','certainty="asserted")|kw')
# Add regression for earlier cue encountered before expense alias.
s=s.replace('    def test_different_role(self):','    def test_expense_after_other_cue(self):\n        a,l=make_atoms(req(target=["喝紅茶","花了七十元"],conditions=[cond("price",70,source="七十元")]))\n        self.assertEqual(len(a),2)\n    def test_different_role(self):')
p.write_text(s,encoding="utf-8")
