from pathlib import Path
import sys,hashlib,json,subprocess
H=Path(__file__).resolve().parent;B=H.parent
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
load=lambda p:json.loads(p.read_text(encoding="utf-8-sig"))
s=load(H/"summary.json");r=load(H/"references.json");d=load(H/"diagnostic.json")
assert len(r)==313 and sum(x["review"]!="pending" for x in r.values())==25
assert (s["historical_rows"],s["compatible_rows"],s["structural_coverage_rows"],s["semantic_reviewed_rows"])==(103,103,56,22)
assert [(s["paired11"][m]["sts_pass"],s["paired11"][m]["sts_fail"],s["paired11"][m]["sts_unknown"]) for m in ("B","F")]==[(6,4,1),(6,5,0)]
assert [x["id"] for x in d["date_scope"] if x["added"] or x["removed"]]==["Q050"]
assert next(x for x in d["date_scope"] if x["id"]=="Q050")["coverage"]==[{"date":"01-03","total":5,"old":2,"new":5}]
assert not d["C_live_tested"] and s["new_api_calls"]==0
for f,v in load(H/"source-hashes.json").items():assert sha(B/f)==v,f
for n in ("frozen-paired-11-v1","answer-decision-frozen-v1","answer-decision-v2-live","answer-decision-v2","adaptive-retrieval-v1","simplified-hybrid-v1","llm-centric-contract-v2","llm-centric-pilot-v1"):
    p=B/n;assert all(sha(p/f)==v for f,v in load(p/"run-manifest.json")["sha256"].items()),n
logs=[]
for p,n in [(B/"answer-decision-v1/test_decision.py",14),(B/"answer-decision-frozen-v1/test_interface.py",25),(H/"test_compact.py",28)]:
    t=subprocess.run([sys.executable,"-X","utf8","-B",str(p)],capture_output=True,text=True,encoding="utf-8")
    assert t.returncode==0 and f"Ran {n} tests" in t.stderr,t.stderr
    logs.append(t.stdout+t.stderr)
(H/"tests.log").write_text("\n".join(logs),encoding="utf-8")
(H/"LITERATURE.md").write_text((B/"p0-p2-review-v1/DECISION.md").read_text(encoding="utf-8")+"\n\n## Earlier research\n"+(B/"answer-decision-frozen-v1/LITERATURE.md").read_text(encoding="utf-8"),encoding="utf-8")
files={p.name:sha(p) for p in H.iterdir() if p.is_file() and p.name!="run-manifest.json"}
(H/"run-manifest.json").write_text(json.dumps({"sha256":files,"status":"P0_framework_partial_semantic_review_C_offline_prototype","new_api_calls":0,"tests":67,"C_live_tested":False,"full_evaluation":"not_run"},ensure_ascii=False,indent=2),encoding="utf-8")
assert all(sha(H/f)==v for f,v in files.items())
print("SEALED",len(files),"files; 67 tests; P0 partial semantic review; C offline only; no API")
