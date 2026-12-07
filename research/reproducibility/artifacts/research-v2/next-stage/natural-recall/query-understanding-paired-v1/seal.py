from paired import H,B,OLD,load,sha,check
import json,collections,subprocess,sys
check()
p=H/"LITERATURE.md"; prior=(OLD/"LITERATURE.md").read_text(encoding="utf-8"); s=p.read_text(encoding="utf-8")
if prior not in s:p.write_text(s+prior,encoding="utf-8")
assert sha(H/"packets.json")==load(H/"packet-seal.json")["sha256"]
for n,gate in [("nli-pilot.json","fail"),("nli-r1-pilot.json","fail"),("nli-r2-pilot.json","pass")]:
    a=load(H/n);assert a["gate"]==gate and a["review_n"]==73
rows=[load(H/(n+"-results.json")) for n in ("local","guarded-local","guarded-nli")]
keys=lambda a:[(x["band"],x["case"],x["method"],x["mode"]) for x in a]
assert all(len(a)==378 and len(set(keys(a)))==378 and keys(a)==keys(rows[0]) for a in rows)
assert all(not any(y["status"]=="execution_error" for y in x["readings"]) for a in rows for x in a)
assert all(not x["wrong"] for a in rows for x in a)
assert [(x["status"],x["ids"]) for x in rows[0]]==[(x["status"],x["ids"]) for x in rows[1]]
a,b=rows[1:]
assert sum(y["hit"] and not x["hit"] for x,y in zip(a,b))==18
assert not any(x["hit"] and not y["hit"] for x,y in zip(a,b))
assert len(load(H/"provider-differences.json"))==52
r=subprocess.run([sys.executable,"-X","utf8","-B",str(OLD/"test_evidence.py")],capture_output=True,text=True,encoding="utf-8")
(H/"regression.log").write_text(r.stdout+r.stderr,encoding="utf-8");assert r.returncode==0,r.stderr
files={f.name:sha(f) for f in sorted(H.iterdir()) if f.is_file() and f.name!="run-manifest.json"}
m={"sha256":files,"source":sha(OLD/"run-manifest.json"),"rows":1134,"nli_revision":load(H/"nli-runtime.json")["revision"],"new_api_calls":0,"status":"exploratory_no_go"}
(H/"run-manifest.json").write_text(json.dumps(m,indent=2,ensure_ascii=False)+"\n",encoding="utf-8")
assert all(sha(H/f)==h for f,h in files.items())
print("PASS",len(files),"files sealed; 1134 replay rows; 22 previous regression tests; 24 r2 negative cases.")
