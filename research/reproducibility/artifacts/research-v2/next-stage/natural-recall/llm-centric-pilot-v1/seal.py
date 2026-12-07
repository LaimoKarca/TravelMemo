from pathlib import Path
import json,hashlib,subprocess,sys
H=Path(__file__).resolve().parent; B=H.parent
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
load=lambda p:json.loads(p.read_text(encoding="utf-8"))
prior=(B/"cpu-first-pilot-v1/LITERATURE.md").read_text(encoding="utf-8")
p=H/"LITERATURE.md";s=p.read_text(encoding="utf-8")
if prior not in s:p.write_text(s+"\n"+prior,encoding="utf-8")
for n in ("cpu-first-pilot-v1","query-understanding-paired-v1","query-understanding-evidence-v1"):
    p=B/n
    assert all(sha(p/f)==h for f,h in load(p/"run-manifest.json")["sha256"].items()),n
rows=load(H/"results.json");usage=load(H/"usage-summary.json")
assert len(rows)==20 and usage["requests"]==20 and usage["requests_without_verified_usage"]==0
assert {m:sum(x["method"]==m and x["hit"] for x in rows) for m in ("L0","L1","L2","L3")}=={"L0":1,"L1":2,"L2":3,"L3":4}
assert sum(x["wrong"] for x in rows)==1
assert sum(len(x.get("rejected",[])) for x in rows)==6
assert not any(x["status"]=="execution_error" for x in rows)
t=subprocess.run([sys.executable,"-X","utf8","-B",str(H/"test_hybrid.py")],capture_output=True,text=True,encoding="utf-8")
(H/"tests.log").write_text(t.stdout+t.stderr,encoding="utf-8");assert t.returncode==0,t.stderr
files={p.name:sha(p) for p in sorted(H.iterdir()) if p.is_file() and p.name!="run-manifest.json"}
(H/"run-manifest.json").write_text(json.dumps({"sha256":files,"source_manifest":sha(B/"cpu-first-pilot-v1/run-manifest.json"),"status":"D1_no_go","api_calls":20,"d2":"not_run"},ensure_ascii=False,indent=2),encoding="utf-8")
assert all(sha(H/f)==v for f,v in files.items())
print("SEALED",len(files),"files; 20 API calls; 11 tests; D1 no-go")
