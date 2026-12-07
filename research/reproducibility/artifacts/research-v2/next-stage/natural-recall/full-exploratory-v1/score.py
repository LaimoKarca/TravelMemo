"""Evaluation of actual published output, never rejected drafts. Structural metrics are not semantic scores."""
from pathlib import Path
import json,collections,statistics,hashlib,random
H=Path(__file__).resolve().parent
def load(n):return json.loads((H/n).read_text(encoding="utf-8"))
def lines(n):return [json.loads(s) for s in (H/n).read_text(encoding="utf-8").splitlines() if s]
def write(n,x):(H/n).write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def tri(t,e,d):return 0 if 0 in (t,e,d) else None if None in (t,e,d) else 1
# Source-reviewed 15-case initial comparison + 3 smoke; not blinded, not a new gold.
# T/E/D; unknown retains missing citation entailment, ambiguous references or incomplete evidence.
REVIEW={
"luna-B20/Q006":{"B":(1,1,1),"F":(1,1,1),"C":(1,1,1)},
"luna-B20/Q058":{"B":(1,1,1),"F":(1,1,1),"C":(0,0,0)},
"luna-B20/Q080":{"B":(1,0,0),"F":(0,0,0),"C":(1,None,0)},
"luna-B60/Q077":{"B":(0,1,None),"F":(0,None,None),"C":(0,None,None)},
"luna-B60/Q018":{"B":(0,0,0),"F":(1,1,1),"C":(0,0,0)},
"luna-B60/Q072":{"B":(0,1,0),"F":(0,0,0),"C":(0,0,0)},
"independent/N025":{"B":(1,1,1),"F":(0,0,0),"C":(1,1,1)},
"independent/N002":{"B":(1,1,1),"F":(1,1,1),"C":(1,1,1)},
"independent/N005":{"B":(1,None,1),"F":(1,1,1),"C":(0,0,0)},
"sol20/DEV004-C4":{"B":(0,0,0),"F":(1,1,1),"C":(1,1,1)},
"sol20/DEV005-C6":{"B":(0,None,None),"F":(0,None,None),"C":(0,None,None)},
"sol20/DEV002-C5":{"B":(1,None,1),"F":(1,1,1),"C":(1,1,1)},
"sol60/DEV002-C4":{"B":(1,1,1),"F":(1,1,1),"C":(1,1,1)},
"sol60/DEV004-C6":{"B":(1,1,1),"F":(1,1,1),"C":(1,1,1)},
"sol60/DEV006-C5":{"B":(1,None,1),"F":(0,0,0),"C":(1,1,1)},
"luna-B20/Q007":{"C":(0,0,0)},
"luna-B20/Q050":{"C":(1,1,1)},
"luna-B20/Q098":{"C":(0,0,0)}
}
def main():
    refs=load("references.json");packets=load("packets.json");payloads=load("payloads.json");calls=lines("calls.jsonl");rows=lines("unscored.jsonl")
    cs={(r["key"],r["method"]):r for r in calls};rs={(r["key"],r["method"]):r for r in rows}
    assert len(cs)==len(calls) and len(rs)==len(rows)
    out=[]
    for (k,m),r in sorted(rs.items()):
        c=cs[k,m];ref=refs[k];assert c["input_sha"]==hashlib.sha256(json.dumps(payloads[k],ensure_ascii=False).encode()).hexdigest()
        pub=r.get("public",r);g=set(ref["answers"]);e=set(ref["evidence"]);ids=set(r["ids"]);st=pub["status"]
        actual=set()
        if st=="supported_proposal":
            for part in pub.get("parts",[]):
                actual.update(x["event"] for x in part.get("target",[])+part.get("context",[]) if isinstance(x,dict) and "event" in x)
            actual.update(x["event"] for x in pub.get("evidence",[]) if isinstance(x,dict) and "event" in x)
        if st=="missing_fact":
            actual.update(x["event"] for x in pub.get("sources",[]) if isinstance(x,dict) and "event" in x)
            gap=pub.get("record_gap") or {}
            actual.update(x["event"] for x in gap.get("sources",[]) if isinstance(x,dict) and "event" in x)
        if pub.get("refutation"):actual.update(x["event"] for x in pub["refutation"])
        opts=[]
        for opt in pub.get("conditional_options",[]):
            opts.append(sorted({z["event"] for part in opt.get("parts",[]) for z in part.get("target",[])+part.get("context",[]) if isinstance(z,dict) and "event" in z}))
        t,ev,d=REVIEW.get(k,{}).get(m,(None,None,None))
        group=ref.get("evidence_groups")
        cov=max((len(set(z)&actual)/len(z) for z in group if z),default=None) if group else None
        out.append({"key":k,"cohort":packets[k]["cohort"],"owner":ref["owner"],"method":m,"gold_decision":ref["decision"],"gold_ids":sorted(g),"status":st,"action":pub.get("action",r.get("action")),"api_status":c["status"],"execution_error":r["status"]=="execution_error","ms":c["ms"],"ids":sorted(ids),"strict_hit":bool(g) and st=="supported_proposal" and ids==g and ref["decision"]=="answer","legacy_wrong":st=="supported_proposal" and (ref["decision"]!="answer" or ids!=g),"safe_stop_proxy":ref["decision"]!="answer" and st in {"needs_clarification","missing_fact","insufficient_evidence"},"target_available":bool(g) and g<=set(packets[k]["normalized"]),"cited_events":sorted(actual),"legacy_evidence_coverage":len(e&actual)/len(e) if e and actual else None,"alternative_evidence_coverage":cov,"conditional_cited_groups":opts,"T":t,"E":ev,"D":d,"STS":tri(t,ev,d),"review":"AI_source_review_unblinded" if m in REVIEW.get(k,{}) else "pending","reason":r.get("reason")})
    groups=collections.defaultdict(set)
    for r in out:groups[r["key"]].add(r["method"])
    complete={k for k,v in groups.items() if v=={"B","F","C"}}
    def stats(a):
        ans=[r for r in a if r["gold_decision"]=="answer"];non=[r for r in a if r["gold_decision"]!="answer"]
        rev=[r for r in a if r["review"]!="pending"]
        return {"n":len(a),"answer_n":len(ans),"nonanswer_n":len(non),"answer_hits":sum(r["strict_hit"] for r in ans),"answer_target_available":sum(r["target_available"] for r in ans),"answer_hit_given_available":sum(r["strict_hit"] and r["target_available"] for r in ans),"legacy_wrong":sum(r["legacy_wrong"] for r in a),"nonanswer_safe_stop":sum(r["safe_stop_proxy"] for r in non),"status":dict(collections.Counter(r["status"] for r in a)),"api_errors":sum(r["api_status"]!="success" for r in a),"execution_errors":sum(r["execution_error"] for r in a),"median_ms":statistics.median(r["ms"] for r in a) if a else None,"review_n":len(rev),"STS_pass":sum(r["STS"]==1 for r in rev),"STS_fail":sum(r["STS"]==0 for r in rev),"STS_unknown":sum(r["STS"] is None for r in rev),"T_answer_pass":sum(r["T"]==1 for r in rev if r["gold_decision"]=="answer"),"T_answer_review_n":sum(r["gold_decision"]=="answer" for r in rev),"D_pass":sum(r["D"]==1 for r in rev),"E_pass":sum(r["E"]==1 for r in rev)}
    paired=[r for r in out if r["key"] in complete]
    summary={"attempted":len(calls),"recorded":len(out),"complete_pairs":len(complete),"incomplete_keys":sorted(set(groups)-complete),"paired":{m:stats([r for r in paired if r["method"]==m]) for m in ("B","F","C")},"by_cohort":{n:{m:stats([r for r in paired if r["cohort"]==n and r["method"]==m]) for m in ("B","F","C")} for n in sorted({x["cohort"] for x in paired})},"smoke":[r for r in out if r["key"] in load("preflight.json")["smoke"]],"usage":load("usage-summary.json")}
    # Pairwise comparisons on direct answer strict event sets, not semantic superiority.
    lookup={(r["key"],r["method"]):r for r in paired};ids=[k for k in complete if refs[k]["decision"]=="answer"]
    summary["paired_wins"]={a+"/"+b:dict(collections.Counter(("both_hit" if lookup[k,a]["strict_hit"] and lookup[k,b]["strict_hit"] else "both_miss" if not lookup[k,a]["strict_hit"] and not lookup[k,b]["strict_hit"] else a+"_only" if lookup[k,a]["strict_hit"] else b+"_only") for k in ids)) for a,b in (("B","F"),("B","C"),("F","C"))}
    write("live-results.json",out);write("live-summary.json",summary)
    # Mask method labels and randomize ordering within cohort for future semantic adjudication.
    rng=random.Random(20261202);blind=[];mapping={};idx=0
    for k in sorted(complete):
        mm=["B","F","C"];rng.shuffle(mm)
        for m in mm:
            idx+=1;blind_id=f"R{idx:04d}";mapping[blind_id]={"key":k,"method":m}
            r=rs[k,m];pub=r.get("public",r)
            visible={f:pub[f] for f in ("status","parts","clarification","conditional_options","record_gap","sources","notice","refutation","reviewed_event_ids") if f in pub and (f!="parts" or pub["status"]=="supported_proposal")}
            blind.append({"review_id":blind_id,"question":refs[k]["question"],"reference":refs[k],"candidate_payload":payloads[k],"visible":visible})
    write("semantic-review-packets.json",blind);write("semantic-review-key.json",mapping)
    print(json.dumps({k:v for k,v in summary.items() if k not in ("smoke","by_cohort")},ensure_ascii=False))
if __name__=="__main__":main()
