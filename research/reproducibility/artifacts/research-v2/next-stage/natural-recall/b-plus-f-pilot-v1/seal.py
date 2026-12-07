import run as R
from pathlib import Path
import json,hashlib,collections,random
H=R.H
q=R.load(H/"preflight.json");R.verify()
assert R.sha(H/"run.py")==q["code"]
assert R.sha(H/"supplement.py")==R.load(H/"supplement-preflight.json")["runner"]
assert R.sha(H/"schemas.json")==q["schema_sha"]
calls=R.lines("calls.jsonl");rs=R.lines("reviews.jsonl")
assert len(calls)==23 and all(x["status"]=="success" for x in calls)
assert len(rs)==66 and sum(r["status"]=="success" for r in rs)==63
assert all(r["key"]!="luna-B60/Q063" for r in calls+rs)
assert all(r["error"]=="ResearchBudgetExceeded" for r in rs if r["status"]!="success")
keys=[j["key"] for j in q["jobs"]];data=R.load(H/"judge-inputs.json")
ctx,payloads=R.P.contexts()
for r in calls:assert r["input_sha"]==hashlib.sha256(json.dumps(payloads[r["key"]],ensure_ascii=False).encode()).hexdigest()
for r in rs:
    k,p=r["key"],r["pass"];a=dict(data[k]);v=a["responses"][:];random.Random(92017+p*1000+keys.index(k)).shuffle(v);a["responses"]=v
    assert r["input_sha"]==hashlib.sha256(json.dumps(a,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
    if r["status"]=="success":assert sorted(x["id"] for x in r["review"]["results"])==sorted(x["id"] for x in v)
assert len({(r["key"],r["pass"]) for r in rs if r["status"]=="success"})==63
s=R.load(H/"summary.json");u=R.load(H/"combined-usage.json")
assert s["double_reviewed_cases"]==23 and len(R.load(H/"scores.json"))==69
assert [s["methods"][m]["STS"]["1"] for m in ("B","BC","BCF")]==[8,14,13]
assert u["requests"]==151 and u["new"]["requests"]==86 and u["new"]["requests_without_verified_usage"]==0 and u["new"]["halt_reason"] is None
files={f.name:R.sha(f) for f in H.iterdir() if f.is_file() and f.name!="run-manifest.json"}
R.write("run-manifest.json",{"sha256":files,"status":"complete_23_case_prompt_pilot_BC_preferred_not_deployed","excluded":["luna-B60/Q063"],"cases":23,"outputs":69,"new_calls":86,"total_calls":151,"committed_usd":u["committed_usd"],"production_deployed":False})
assert all(R.sha(H/f)==v for f,v in files.items())
print("SEALED",len(files),"files; 23 paired cases; 69 scored; original unchanged; BC preferred")
