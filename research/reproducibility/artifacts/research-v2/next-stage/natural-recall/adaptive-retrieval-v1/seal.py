from pathlib import Path
import json,hashlib,subprocess,sys
H=Path(__file__).resolve().parent;B=H.parent;P=B/"simplified-hybrid-v1"
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
load=lambda p:json.loads(p.read_text(encoding="utf-8"))
for n in ("simplified-hybrid-v1","llm-centric-contract-v2","llm-centric-pilot-v1","cpu-first-pilot-v1"):
    q=B/n
    assert all(sha(q/f)==h for f,h in load(q/"run-manifest.json")["sha256"].items()),n
pre=load(H/"preflight.json")
assert pre["source"]==sha(P/"run-manifest.json") and pre["packets"]==sha(H/"packets.json") and pre["corpus"]==sha(B/"formal-v1/corpus20.json")
assert all(sha(H/f)==h for f,h in pre["code"].items())
r=load(H/"results.json");u=load(H/"usage-summary.json");s=load(H/"summary.json")
assert len(r)==16 and u["requests"]==12 and u["requests_without_verified_usage"]==0 and sum(x["reused"] for x in r)==4
assert [(s["methods"][m]["hits"],s["methods"][m]["wrong"],s["methods"][m]["safe_stop"]) for m in ("R","A")]==[(3,0,3),(4,1,2)]
assert not any(x["status"]=="execution_error" for x in r)
assert next(x for x in r if x["id"]=="Q046" and x["method"]=="A")["coverage"]["reviewed"]==5
p=H/"LITERATURE.md";prior=(P/"LITERATURE.md").read_text(encoding="utf-8");s=p.read_text(encoding="utf-8")
if prior not in s:p.write_text(s+"\n"+prior,encoding="utf-8")
t=subprocess.run([sys.executable,"-X","utf8","-B",str(H/"test_adaptive.py")],capture_output=True,text=True,encoding="utf-8")
(H/"tests.log").write_text(t.stdout+t.stderr,encoding="utf-8");assert t.returncode==0,t.stderr
files={f.name:sha(f) for f in sorted(H.iterdir()) if f.is_file() and f.name!="run-manifest.json"}
(H/"run-manifest.json").write_text(json.dumps({"sha256":files,"source":sha(P/"run-manifest.json"),"status":"D1_no_go","api_calls":12,"reused":4,"d2":"not_run"},ensure_ascii=False,indent=2),encoding="utf-8")
assert all(sha(H/f)==h for f,h in files.items())
print("SEALED",len(files),"files; 12 API calls; 11 tests; D1 no-go")
