from pathlib import Path
import json,hashlib,subprocess,sys
H=Path(__file__).resolve().parent; B=H.parent; PRIOR=B/"llm-centric-pilot-v1"
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
load=lambda p:json.loads(p.read_text(encoding="utf-8"))
p=H/"LITERATURE.md";s=p.read_text(encoding="utf-8");prior=(PRIOR/"LITERATURE.md").read_text(encoding="utf-8")
if prior not in s:p.write_text(s+"\n"+prior,encoding="utf-8")
for n in ("llm-centric-pilot-v1","cpu-first-pilot-v1","query-understanding-paired-v1"):
    q=B/n
    assert all(sha(q/f)==h for f,h in load(q/"run-manifest.json")["sha256"].items()),n
pre=load(H/"preflight.json");assert pre["runner_sha"]==sha(H/"run_v2.py") and pre["contract_sha"]==sha(H/"contract_v2.py")
rows=load(H/"results.json");usage=load(H/"usage-summary.json");fix=load(H/"binding-results.json")
assert len(rows)==20 and usage["requests"]==20 and usage["requests_without_verified_usage"]==0
assert {m:sum(x["method"]==m and x["hit"] for x in rows) for m in ("L0","L1","L2","L3")}=={"L0":1,"L1":4,"L2":2,"L3":5}
assert not any(x["wrong"] or x["status"]=="execution_error" for x in rows)
assert sum(len(x.get("rejected",[])) for x in rows)==4
assert len(fix)==2 and sum(x["hit"] for x in fix)==1 and next(x for x in fix if x["method"]=="L2")["hit"]
logs=[]
for name in ("test_v2.py","test_binding.py"):
    t=subprocess.run([sys.executable,"-X","utf8","-B",str(H/name)],capture_output=True,text=True,encoding="utf-8")
    logs.append(t.stdout+t.stderr)
    assert t.returncode==0,t.stderr
(H/"tests.log").write_text("\n".join(logs),encoding="utf-8")
files={p.name:sha(p) for p in sorted(H.iterdir()) if p.is_file() and p.name!="run-manifest.json"}
(H/"run-manifest.json").write_text(json.dumps({"sha256":files,"source_manifest":sha(PRIOR/"run-manifest.json"),"status":"D1_no_go","api_calls":20,"offline_binding_replay":2,"d2":"not_run"},ensure_ascii=False,indent=2),encoding="utf-8")
assert all(sha(H/f)==v for f,v in files.items())
print("SEALED",len(files),"files; 20 API calls; 21 tests; 2 offline replay rows; D1 no-go")
