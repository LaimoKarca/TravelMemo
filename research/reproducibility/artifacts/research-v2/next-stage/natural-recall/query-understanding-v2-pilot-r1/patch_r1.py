from pathlib import Path
p=Path(__file__).with_name("typed_executor.py")
s=p.read_text(encoding="utf-8")
old='if r.get("exclude_same_event") or r.get("exclude_same_place"):return "exclusion constraints"'
new='if r.get("exclude_same_place") or (r.get("exclude_same_event") and op not in {"AFTER","BEFORE","NEXT","PREVIOUS","BETWEEN","NTH_AFTER"}):return "exclusion constraints"'
assert old in s
p.write_text(s.replace(old,new),encoding="utf-8")
p=Path(__file__).with_name("test_executor.py")
s=p.read_text(encoding="utf-8")
s=s.replace('    def test_previous(self):','    def test_redundant_exclusion(self):\n        v=fixture().run_request("A",r("NEXT",["甲車站"],exclude_same_event=True),[])\n        self.assertEqual(v["ids"],["b"])\n    def test_previous(self):')
p.write_text(s,encoding="utf-8")
