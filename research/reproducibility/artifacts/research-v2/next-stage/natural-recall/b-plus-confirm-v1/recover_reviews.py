from confirm import *
def main():
    q=preflight();assert not (H/"recovery-reviews.jsonl").exists()
    u=load(H/"usage-summary.json");assert u["halt_reason"] is None and u["requests_without_verified_usage"]==0
    assert load(H/"generation-summary.json")["fresh_success"]==368
    data=load(H/"judge-inputs.json");assert len(data)==207
    original=lines("reviews.jsonl");bad=[r for r in original if r["status"]!="success"]
    assert bad and all(r.get("error")=="review_id_mismatch" and r.get("response_status")=="completed" and "review" in r and not r.get("http_status") for r in bad)
    # Ledger confirms all transmissions had verified usage. Do not resume provider errors.
    assert u["requests"]==368+len(original)
    done={(r["key"],r["pass"]):r for r in original if r["status"]=="success"}
    assert len(done)==len(original)-len(bad)
    failed={(r["key"],r["pass"]) for r in bad}
    l=ResearchBudget(H/"usage.jsonl",q["budget"],input_rate="0.14",output_rate="0.55",max_requests=q["max_requests"],max_input_tokens=180000,stop_on_unknown_usage=True)
    assert not l.halted and l.summary()["requests"]==u["requests"]
    s=Settings(_env_file=P.ROOT/".env");assert s.openai_api_key
    idx={k:i for i,k in enumerate(data)}
    def payload(k,p):
        d=dict(data[k]);a=d["responses"][:];random.Random(92017+p*1000+idx[k]).shuffle(a);d["responses"]=a
        return json.dumps(d,ensure_ascii=False,separators=(",",":")),a
    for r in bad:assert r["input_sha"]==digest(payload(r["key"],r["pass"])[0])
    write("recovery-preflight.json",{"original_reviews":sha(H/"reviews.jsonl"),"addendum":sha(H/"REVIEW_RECOVERY.md"),"runner":sha(Path(__file__)),"failed":[list(t) for t in sorted(failed)],"prior_requests":u["requests"]})
    def one(k,p):
        if (k,p) in done:return True
        if l.halted:return False
        a,resp=payload(k,p);rec={"key":k,"pass":p,"status":"failed","input_sha":digest(a),"explicit_recovery":True}
        try:
            r=call(s,l,P.judge.PROMPT if p==1 else P.judge.PROMPT2,a,P.judge.Batch,4500);obj=parse(r,rec)
            if obj is not None:
                rec["review"]=obj.model_dump()
                expected=sorted(z["id"] for z in resp);actual=sorted(z.id for z in obj.results)
                if expected==actual:rec["status"]="success"
                else:rec.update(error="review_id_mismatch",expected=expected,actual=actual)
        except Exception as e:error(rec,e)
        append("recovery-reviews.jsonl",rec);usage(q,l)
        print("RECOVERY",k,p,rec["status"],rec.get("error"),flush=True)
        if rec["status"]=="success":done[k,p]=rec
        return rec["status"]=="success" and not l.halted
    def sig(r):return {z["id"]:tuple(z[f] for f in ("T","E","D","unsupported","action")) for z in r["review"]["results"]}
    for k in sorted({k for k,p in failed}):
        if not one(k,1) or not one(k,2):return
        if sig(done[k,1])!=sig(done[k,2]) and not one(k,3):return
    usage(q,l)
    print("RECOVERY FINISHED",len(lines("recovery-reviews.jsonl")),flush=True)
if __name__=="__main__":main()
