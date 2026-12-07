from judge import *
verify()
pre=load(H/"preflight.json");assert pre["source"]==sha(S/"run-manifest.json") and pre["jobs"]==sha(H/"jobs.json") and pre["mapping"]==sha(H/"mapping.json") and pre["runner"]==sha(H/"judge.py")
jobs=load(H/"jobs.json");lookup={j["job"]:j for j in jobs};rs=readlines("reviews.jsonl");attempts=readlines("attempts.jsonl");disag=load(H/"disagreements.json");u=load(H/"usage-summary.json")
assert len(jobs)==208 and len(disag)==74 and len(rs)==len(attempts)==u["requests"]==490 and u["requests_without_verified_usage"]==0
assert all(r["status"]=="success" for r in rs)
assert {(r["job"],r["pass"]) for r in rs}=={(r["job"],r["pass"]) for r in attempts}=={(j["job"],p) for j in jobs for p in (1,2)}|{(k,3) for k in disag}
for r in rs:
    j=lookup[r["job"]];d=dict(j["data"]);a=list(d["responses"]);random.Random(92017+r["pass"]*1000+int(j["job"][1:])).shuffle(a);d["responses"]=a
    assert r["input_sha"]==hashlib.sha256(json.dumps(d,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
    assert sorted(x["id"] for x in r["review"]["results"])==sorted(x["id"] for x in a)
s=load(H/"summary.json");assert s["fully_double_reviewed"]==624 and s["successful_requests"]==490
assert [s["methods"][m]["STS"]["1"] for m in ("B","F","C")]==[154,129,136]
assert [s["methods"][m]["unsupported"]["yes"] for m in ("B","F","C")]==[14,2,6]
files={f.name:sha(f) for f in H.iterdir() if f.is_file() and f.name!="run-manifest.json"}
write("run-manifest.json",{"sha256":files,"status":"complete_AI_semantic_review_B_preferred_controlled_integration_not_deployed","source_manifest":pre["source"],"paired_cases":208,"outputs":624,"api_calls":490,"budget_ceiling_usd":"5","committed_usd":u["committed_usd"],"production_deployed":False})
assert all(sha(H/f)==v for f,v in files.items())
print("SEALED",len(files),"files; 624 outputs; 490 reviews; B preferred controlled integration; no deployment")