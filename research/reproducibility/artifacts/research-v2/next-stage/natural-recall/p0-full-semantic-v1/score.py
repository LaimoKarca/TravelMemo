"""Aggregate independent rating passes; missing observations stay unknown."""
from judge import *
def majority(v,unknown):
    if len(v)<2:return unknown
    c=collections.Counter(v);a,n=c.most_common(1)[0]
    return a if n>=2 else unknown
def sts(t,e,d):return 0 if 0 in (t,e,d) else 1 if (t,e,d)==(1,1,1) else 2
def main():
    verify();pre=load(H/"preflight.json")
    assert pre["source"]==sha(S/"run-manifest.json") and pre["jobs"]==sha(H/"jobs.json") and pre["runner"]==sha(H/"judge.py")
    jobs=load(H/"jobs.json");mapping=load(H/"mapping.json");ref=load(S/"references.json");old={(r["key"],r["method"]):r for r in load(S/"live-results.json")}
    rec=readlines("reviews.jsonl");assert len({(r["job"],r["pass"]) for r in rec})==len(rec)
    by=collections.defaultdict(list)
    for r in rec:
        if r["status"]=="success":by[r["job"]].append(r)
    fields=("T","E","D","unsupported","action");rows=[];ag=collections.Counter();agden=0;refrows=[]
    for j in jobs:
        k=j["key"];rs=sorted(by[j["job"]],key=lambda x:x["pass"])
        refrows.append({"key":k,"status":majority([x["review"]["reference_status"] for x in rs],"uncertain"),"passes":[{"pass":x["pass"],"status":x["review"]["reference_status"],"reason":x["review"]["reference_reason"]} for x in rs]})
        for v in j["data"]["responses"]:
            i=v["id"];m=mapping[i]["method"];assert mapping[i]["key"]==k
            judges=[{"pass":x["pass"],**next(y for y in x["review"]["results"] if y["id"]==i)} for x in rs]
            if len(judges)>=2:
                agden+=1
                for f in fields:ag[f]+=judges[0][f]==judges[1][f]
                ag["STS"]+=sts(*(judges[0][f] for f in ("T","E","D")))==sts(*(judges[1][f] for f in ("T","E","D")))
            scores={f:majority([x[f] for x in judges],2 if f in ("T","E","D") else "uncertain" if f=="unsupported" else "other") for f in fields}
            scores["STS"]=sts(*(scores[f] for f in ("T","E","D")))
            rows.append({"id":i,"key":k,"method":m,"cohort":k.split("/")[0],"owner":ref[k]["owner"],"gold_decision":ref[k]["decision"],"status":v["visible"]["status"],"strict_hit":old[k,m]["strict_hit"],"old_semantic":{f:old[k,m].get(f) for f in ("T","E","D","STS")},**scores,"n_reviews":len(judges),"judges":judges})
    assert len(rows)==624
    def stats(a):
        return {"n":len(a),**{f:dict(collections.Counter(r[f] for r in a)) for f in ("T","E","D","STS","unsupported","action")},"strict_hit":sum(r["strict_hit"] for r in a),"clarifications":sum(r["status"]=="needs_clarification" for r in a),"clarifications_D_fail":sum(r["status"]=="needs_clarification" and r["D"]==0 for r in a),"fact_claim_n":sum(r["unsupported"] in ("yes","no") for r in a),"review_counts":dict(collections.Counter(r["n_reviews"] for r in a))}
    methods=("B","F","C");groups={m:[r for r in rows if r["method"]==m] for m in methods}
    summary={"n":len(rows),"fully_double_reviewed":sum(r["n_reviews"]>=2 for r in rows),"successful_requests":sum(r["status"]=="success" for r in rec),"first_two_agreement_n":agden,"first_two_agreement":dict(ag),"reference_status":dict(collections.Counter(x["status"] for x in refrows)),"methods":{m:stats(a) for m,a in groups.items()},"answer":{m:stats([r for r in a if r["gold_decision"]=="answer"]) for m,a in groups.items()},"nonanswer":{m:stats([r for r in a if r["gold_decision"]!="answer"]) for m,a in groups.items()},"by_cohort":{n:{m:stats([r for r in a if r["cohort"]==n]) for m,a in groups.items()} for n in sorted({r["cohort"] for r in rows})},"by_decision":{n:{m:stats([r for r in a if r["gold_decision"]==n]) for m,a in groups.items()} for n in sorted({r["gold_decision"] for r in rows})}}
    lookup={(r["key"],r["method"]):r for r in rows};clusters=collections.defaultdict(list)
    for j in jobs:clusters[ref[j["key"]]["owner"]].append(j["key"])
    owners=sorted(clusters);rng=random.Random(92017);diffs=collections.defaultdict(list)
    pair={}
    for a,b in (("B","C"),("F","C"),("B","F")):
        pair[a+"/"+b]=dict(collections.Counter(str(lookup[j["key"],a]["STS"])+"/"+str(lookup[j["key"],b]["STS"]) for j in jobs))
    for _ in range(2000):
        keys=[k for o in rng.choices(owners,k=len(owners)) for k in clusters[o]]
        for a,b in (("C","B"),("C","F")):
            for f in ("STS","T","D"):
                diffs[a+"-"+b+"/"+f].append(sum(int(lookup[k,a][f]==1)-int(lookup[k,b][f]==1) for k in keys)/len(keys))
    summary["paired_STS"]=pair;summary["cluster_bootstrap"]={"n":len(owners),"replicates":2000,"ci":{k:[sorted(v)[49],sorted(v)[1949]] for k,v in diffs.items()}}
    hist=[r for r in rows if r["old_semantic"]["STS"] is not None];summary["prior_unblinded_comparison"]={"n":len(hist),"agreement":{f:sum(r[f]==r["old_semantic"][f] for r in hist if r["old_semantic"][f] is not None) for f in ("T","E","D","STS")},"denominator":{f:sum(r["old_semantic"][f] is not None for r in hist) for f in ("T","E","D","STS")}}
    write("scores.json",rows);write("reference-review.json",refrows);write("summary.json",summary)
    print(json.dumps({k:v for k,v in summary.items() if k not in ("by_cohort","by_decision")},ensure_ascii=False))
if __name__=="__main__":main()
