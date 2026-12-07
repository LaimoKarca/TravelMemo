from pathlib import Path
p=Path(__file__).with_name("hybrid.py")
s=p.read_text(encoding="utf-8")
old='corpus=load(B/"formal-v1/corpus20.json");owners={q["owner_id"] for q in qs.values()}'
assert old in s
s=s.replace(old,'corpus=load(B/"formal-v1/corpus20.json");assert corpus.get("synthetic") is True;owners={q["owner_id"] for q in qs.values()}')
p.write_text(s,encoding="utf-8")
