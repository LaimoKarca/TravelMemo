from pathlib import Path
import json,hashlib,subprocess,sys
H=Path(__file__).resolve().parent;B=H.parent;OLD=B/"llm-centric-contract-v2"
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
load=lambda p:json.loads(p.read_text(encoding="utf-8"))
p=H/"LITERATURE.md";s=p.read_text(encoding="utf-8");prior=(OLD/"LITERATURE.md").read_text(encoding="utf-8")
if prior not in s:p.write_text(s+"\n"+prior,encoding="utf-8")
for n in ("llm-centric-contract-v2","llm-centric-pilot-v1","cpu-first-pilot-v1"):
    q=B/n
    assert all(sha(q/f)==h for f,h in load(q/"run-manifest.json")["sha256"].items()),n
pre=load(H/"preflight.json")
for key,f in (("packets","packets.json"),("runner","run.py"),("simple","simple.py")):assert pre[key]==sha(H/f)
assert pre["corpus"]==sha(B/"formal-v1/corpus20.json")
rows=load(H/"results.json");replay=load(H/"link-results.json");usage=load(H/"usage-summary.json")
assert len(rows)==15 and len(replay)==10 and usage["requests"]==20 and usage["requests_without_verified_usage"]==0
assert {m:sum(x["method"]==m and x["hit"] for x in rows) for m in ("SR","SG","TG")}=={"SR":1,"SG":3,"TG":1}
assert {m:sum(x["method"]==m and x["hit"] for x in replay) for m in ("SR","SG")}=={"SR":2,"SG":4}
assert not any(x["wrong"] or x["status"]=="execution_error" for x in rows+replay)
assert sum(bool(x["cross_part_links"]) for x in replay)==2
cov=load(H/"candidate-coverage.json")
assert len(cov)==5 and all(x["R"]==x["G"]==x["gold"] for x in cov)
logs=[]
for name in ("test_simple.py","test_links.py"):
    t=subprocess.run([sys.executable,"-X","utf8","-B",str(H/name)],capture_output=True,text=True,encoding="utf-8")
    logs.append(t.stdout+t.stderr);assert t.returncode==0,t.stderr
(H/"tests.log").write_text("\n".join(logs),encoding="utf-8")
files={p.name:sha(p) for p in sorted(H.iterdir()) if p.is_file() and p.name!="run-manifest.json"}
(H/"run-manifest.json").write_text(json.dumps({"sha256":files,"source":sha(OLD/"run-manifest.json"),"status":"D1_no_go","api_calls":20,"offline_replays":10,"d2":"not_run"},ensure_ascii=False,indent=2),encoding="utf-8")
assert all(sha(H/f)==v for f,v in files.items())
print("SEALED",len(files),"files; 20 API calls; 14 tests; 10 offline replays; D1 no-go")
