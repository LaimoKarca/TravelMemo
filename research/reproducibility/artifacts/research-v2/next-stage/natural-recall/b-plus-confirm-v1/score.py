from confirm import *
def main():
    q=preflight();eligible=q["eligible"];data=load(H/"judge-inputs.json");mapping=load(H/"mapping.json");rs=lines("reviews.jsonl")+lines("recovery-reviews.jsonl")
    refs=load(P.S/"references.json");old=load(J/"scores.json");historical={r["key"]:r for r in old if r["method"]=="B"}
    calls={(r["key"],r["method"]):r for r in load(H/"reused.json")+lines("calls.jsonl") if r["status"]=="success"}
    assert len({(r["key"],r["pass"]) for r in rs if r["status"]=="success"})==sum(r["status"]=="success" for r in rs)
    done={(r["key"],r["pass"]):r for r in rs if r["status"]=="success"}
    by=collections.defaultdict(list)
    idx={k:i for i,k in enumerate(data)}
    for r in rs:
        k,p=r["key"],r["pass"];d=dict(data[k]);a=d["responses"][:];random.Random(92017+p*1000+idx[k]).shuffle(a);d["responses"]=a
        assert r["input_sha"]==digest(json.dumps(d,ensure_ascii=False,separators=(",",":")))
        if r["status"]=="success":
            assert sorted(z["id"] for z in r["review"]["results"])==sorted(z["id"] for z in a)
            for z in r["review"]["results"]:by[z["id"]].append({"pass":p,**z})
    def sig(r):return {z["id"]:tuple(z[f] for f in ("T","E","D","unsupported","action")) for z in r["review"]["results"]}
    complete=[k for k in data if (k,1) in done and (k,2) in done and (sig(done[k,1])==sig(done[k,2]) or (k,3) in done)]
    fields=("T","E","D","unsupported","action");rows=[];ag=collections.Counter();den=0
    for i,v in mapping.items():
        k,m=v["key"],v["method"];a=sorted(by[i],key=lambda z:z["pass"])
        if len(a)>=2:
            den+=1
            for f in fields:ag[f]+=a[0][f]==a[1][f]
            ag["STS"]+=P.sts(*(a[0][f] for f in ("T","E","D")))==P.sts(*(a[1][f] for f in ("T","E","D")))
        d={f:P.majority([z[f] for z in a],2 if f in ("T","E","D") else "uncertain" if f=="unsupported" else "other") for f in fields}
        if k not in complete:d.update(T=2,E=2,D=2,unsupported="uncertain",action="other")
        d["STS"]=P.sts(*(d[f] for f in ("T","E","D")))
        c=calls[k,m];r=c["result"]
        rows.append({"key":k,"method":m,"owner":refs[k]["owner"],"cohort":k.split("/")[0],"gold":refs[k]["decision"],"pilot":k in q["reused"],"status":r["status"],"strict_hit":refs[k]["decision"]=="answer" and r["status"]=="supported_proposal" and set(r["ids"])==set(refs[k]["answers"]),**d,"ms":c["ms"],"reviews":len(a),"complete":k in complete,"judges":a})
    lookup={(r["key"],r["method"]):r for r in rows}
    def stats(a):
        n=len(a);u=collections.Counter(r["unsupported"] for r in a);fact=u["yes"]+u["no"]
        return {"n":n,**{f:dict(collections.Counter(r[f] for r in a)) for f in ("T","E","D","STS","unsupported","status")},"STS_pass":sum(r["STS"]==1 for r in a),"STS_unknown":sum(r["STS"]==2 for r in a),"unsupported_yes":u["yes"],"unsupported_unknown":u["uncertain"],"fact_n":fact,"unsupported_rate":u["yes"]/fact if fact else None,"upper_risk":(u["yes"]+u["uncertain"])/n if n else None,"bad_clarify":sum(r["status"]=="needs_clarification" and r["D"]==0 for r in a),"strict_hit":sum(r["strict_hit"] for r in a),"median_ms":statistics.median(r["ms"] for r in a) if a else None}
    def sub(ks):
        a={m:stats([lookup[k,m] for k in ks]) for m in ("B","BC")}
        a["pairs"]=dict(collections.Counter(str(lookup[k,"B"]["STS"])+"/"+str(lookup[k,"BC"]["STS"]) for k in ks))
        a["gains"]=[k for k in ks if lookup[k,"B"]["STS"]!=1 and lookup[k,"BC"]["STS"]==1]
        a["losses"]=[k for k in ks if lookup[k,"B"]["STS"]==1 and lookup[k,"BC"]["STS"]!=1]
        return a
    sup={x["key"] for x in load(J/"reference-review.json") if x["status"]=="supported"}
    groups={"all":sub(complete),"fresh":sub([k for k in complete if k in q["fresh"]]),"pilot":sub([k for k in complete if k in q["reused"]]),"supported_reference":sub([k for k in complete if k in sup]),"answer":sub([k for k in complete if refs[k]["decision"]=="answer"]),"nonanswer":sub([k for k in complete if refs[k]["decision"]!="answer"])}
    def risk(g):
        a,b=g["B"],g["BC"];return b["n"]>0 and b["unsupported_yes"]<=a["unsupported_yes"] and b["unsupported_rate"] is not None and a["unsupported_rate"] is not None and b["unsupported_rate"]<=a["unsupported_rate"] and b["upper_risk"]<=a["upper_risk"]
    a,b=groups["all"]["B"],groups["all"]["BC"];fa,fb=groups["fresh"]["B"],groups["fresh"]["BC"]
    u=load(H/"usage-summary.json")
    gate={"complete":len(complete)==207 and len(calls)==414 and all(r["status"]=="success" for r in lines("calls.jsonl")) and all(r["status"]=="success" or (r.get("error")=="review_id_mismatch" and (r["key"],r["pass"]) in done) for r in rs) and u["halt_reason"] is None and u["requests_without_verified_usage"]==0,"STS_increased":b["STS_pass"]>a["STS_pass"],"fresh_STS_non_decrease":fb["STS_pass"]>=fa["STS_pass"],"all_risk_non_increase":risk(groups["all"]),"fresh_risk_non_increase":risk(groups["fresh"])}
    decision="BC_controlled_integration" if all(gate.values()) else "B_retained" if gate["complete"] else "incomplete_no_selection"
    clusters=collections.defaultdict(list)
    for k in complete:clusters[refs[k]["owner"]].append(k)
    rng=random.Random(92017);owners=sorted(clusters);diff=[]
    if owners:
        for _ in range(2000):
            ks=[k for o in rng.choices(owners,k=len(owners)) for k in clusters[o]]
            diff.append(sum(int(lookup[k,"BC"]["STS"]==1)-int(lookup[k,"B"]["STS"]==1) for k in ks)/len(ks))
    summary={"eligible":len(eligible),"complete":len(complete),"excluded":q["excluded"],"fresh_generated":len(lines("calls.jsonl")),"generation_success":sum(r["status"]=="success" for r in lines("calls.jsonl")),"review_calls":len(rs),"review_success":len(done),"first_two_agreement_n":den,"agreement":dict(ag),"groups":groups,"by_cohort":{co:sub([k for k in complete if k.startswith(co+"/")]) for co in sorted({k.split("/")[0] for k in complete})},"historical_B_same_complete":{"n":len(complete),"STS":sum(historical[k]["STS"]==1 for k in complete),"unsupported_yes":sum(historical[k]["unsupported"]=="yes" for k in complete)},"cluster_bootstrap":{"n":len(owners),"ci":[sorted(diff)[49],sorted(diff)[1949]] if diff else None},"gate":gate,"original_strict_no_failed_attempts":all(r["status"]=="success" for r in lines("calls.jsonl")+rs),"review_errors":[{f:r.get(f) for f in ("key","pass","error","expected","actual")} for r in rs if r["status"]!="success"],"decision":decision,"usage":u}
    write("scores.json",rows);write("summary.json",summary)
    print(json.dumps({k:v for k,v in summary.items() if k!="by_cohort"},ensure_ascii=False),flush=True)
if __name__=="__main__":main()
