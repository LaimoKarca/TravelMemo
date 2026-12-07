from confirm import *
q=preflight();s=load(H/"summary.json");u=load(H/"usage-summary.json")
c=lines("calls.jsonl");r=lines("reviews.jsonl");x=lines("recovery-reviews.jsonl")
assert len(c)==368 and all(z["status"]=="success" for z in c)
assert len(r)==484 and len(x)==3 and sum(z["status"]=="success" for z in r+x)==486
assert all(z["key"]!="luna-B60/Q063" for z in c+r+x)
assert len({(z["key"],z["pass"]) for z in r+x if z["status"]=="success"})==486
assert s["complete"]==207 and len(load(H/"scores.json"))==414 and s["decision"]=="B_retained"
assert [s["groups"]["all"][m]["STS_pass"] for m in ("B","BC")]==[144,155]
assert [s["groups"]["all"][m]["unsupported_yes"] for m in ("B","BC")]==[6,12]
assert u["requests"]==855 and u["requests_without_verified_usage"]==0 and Decimal(u["cumulative_committed_usd"])<=5
rp=load(H/"recovery-preflight.json");assert rp["original_reviews"]==sha(H/"reviews.jsonl") and rp["addendum"]==sha(H/"REVIEW_RECOVERY.md") and rp["runner"]==sha(H/"recover_reviews.py")
ctx,payloads=P.contexts()
for z in c:assert z["input_sha"]==digest(json.dumps(payloads[z["key"]],ensure_ascii=False))
files={f.name:sha(f) for f in H.iterdir() if f.is_file() and f.name!="run-manifest.json"}
write("run-manifest.json",{"sha256":files,"status":"completed_B_retained_BC_no_go_risk","eligible_pairs":207,"outputs":414,"new_calls":855,"excluded":q["excluded"],"decision":s["decision"],"gate":s["gate"],"committed_usd":u["committed_usd"],"production_deployed":False,"codex_handoff_prepared":True,"codex_integration_executed":False})
assert all(sha(H/f)==v for f,v in files.items())
print("SEALED",len(files),"files; 207 pairs; B retained; handoff prepared; no product change")
