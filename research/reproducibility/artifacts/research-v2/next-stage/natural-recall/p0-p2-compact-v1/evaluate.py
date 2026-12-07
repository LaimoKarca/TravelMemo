"""Offline evaluation; no calls, no modification of sources."""
from pathlib import Path
import json,hashlib,collections
from references import REF,JUDGMENTS
H=Path(__file__).resolve().parent;B=H.parent
def load(p):return json.loads(p.read_text(encoding="utf-8-sig"))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def write(n,x):(H/n).write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def tri(t,e,d):return 0 if 0 in (t,e,d) else None if None in (t,e,d) else 1
def event_coverage(groups,cited):
    return max((len(set(g)&set(cited))/len(g) for g in groups if g),default=None)
def main():
    files={}
    def read(rel):
        p=B/rel;files[rel]=sha(p);return load(p)
    for n in ("frozen-paired-11-v1","answer-decision-frozen-v1","answer-decision-v2-live","answer-decision-v2","adaptive-retrieval-v1","simplified-hybrid-v1","llm-centric-contract-v2","llm-centric-pilot-v1"):
        p=B/n;assert all(sha(p/f)==v for f,v in load(p/"run-manifest.json")["sha256"].items()),n
        files[n+"/run-manifest.json"]=sha(p/"run-manifest.json")
    refs={};inventory={}; original=read("formal-v1/questions.json")
    for band in ("20","60"):
        q=read("p6-v1/luna/revision/questions"+band+".json");labels=read("p6-v1/luna/revision/labels"+band+".json")
        corpus=read("formal-v1/corpus"+band+".json");es={e["id"]:e for e in corpus["events"]}
        revised_ids={r["case_id"] for r in q}
        for row in q+[x for x in original if x["case_id"] not in revised_ids]:
            i=row["case_id"];l=labels.get(i);k="Luna"+band+"/"+i
            r={"question":row["query_text"],"owner":row["owner_id"],"decision":l["decision"] if l else None,"legacy_gold":l["answers"] if l else None,"legacy_evidence":l["evidence"] if l else None,"source":"P6 revised existing labels; mixed AI/author","review":"pending","answer_type":None,"answer_values":None,"evidence_groups":None,"scope":None}
            if band=="20" and i in REF:
                assert l
                typ,values,groups,scope=REF[i]
                assert all(j in es and es[j]["owner_id"]==row["owner_id"] for g in groups for j in g)
                r.update(review="source_reviewed_AI_development",answer_type=typ,answer_values=values,evidence_groups=groups,scope=scope,source_notes={j:{"notes":es[j]["notes"],"place":es[j]["place_name"],"date":es[j]["date"],"city":es[j]["city"]} for g in groups for j in g})
            refs[k]=r
        inventory["Luna"+band]={"original_questions":len(original),"questions_in_revision":len(q),"unresolved_original":len(original)-len(q),"labels":len(labels),"decisions":dict(collections.Counter(l["decision"] for l in labels.values())),"reviewed_answer_value_refs":sum(k.startswith("Luna"+band+"/") and r["review"]!="pending" for k,r in refs.items())}
    for name in ("independent","sol20","sol60"):
        a=read("recovery-and-retrieval-v1/recovery/v2/"+name+".json")
        inventory[name]={"source":"recovery/v2; post-hoc, not independent blind gold","rows":len(a),"candidate_labels":sum(bool(r.get("candidate_label")) for r in a),"status_counts":dict(collections.Counter(r["validation_status"] for r in a)),"answer_value_refs_reviewed":0}
        for row in a:
            i=row["question_id"];l=row.get("candidate_label")
            refs[name+"/"+i]={"question":row["query_text"],"owner":row["owner_id"],"decision":l.get("decision") if l else None,"legacy_gold":l.get("answers") if l else None,"legacy_evidence":l.get("evidence") if l else None,"review":"pending","answer_type":None,"answer_values":None,"evidence_groups":None,"scope":None,"source":"recovery/v2","validation_status":row["validation_status"]}
    # Freeze source-based reference artifact before result access in this script.
    write("references.json",refs);write("inventory.json",inventory)
    runs={"adaptive-retrieval-v1":"adaptive-retrieval-v1","answer-decision-v1":"answer-decision-v1","answer-decision-v2":"answer-decision-v1","answer-decision-v2-live":"answer-decision-v1","answer-decision-frozen-v1":"answer-decision-v1","frozen-paired-11-v1":"frozen-paired-11-v1","simplified-hybrid-v1":"simplified-hybrid-v1"}
    records=[]
    for run,packetdir in runs.items():
        p=read(packetdir+"/packets.json");rows=read(run+"/results.json")
        for j,r in enumerate(rows):
            i=r["id"];ref=refs.get("Luna20/"+i);valid=bool(ref and ref["review"]!="pending" and i in p and p[i]["question"]==ref["question"] and p[i]["owner"]==ref["owner"] and set(r.get("gold_ids",[]))==set(ref["legacy_gold"] or []))
            pub=r.get("public",r)
            cited=set()
            # Only accepted parts or accepted public options; never rejected trace.
            if pub["status"]=="supported_proposal":
                for part in pub.get("parts",[]):
                    cited.update(z["event"] for z in part.get("target",[])+part.get("context",[]) if isinstance(z,dict) and "event" in z)
                cited.update(z["event"] for z in pub.get("evidence",[]) if "event" in z)
            if pub.get("record_gap"):cited.update(z["event"] for z in pub["record_gap"]["sources"])
            option_groups=[]
            for opt in pub.get("conditional_options",[]):
                branch=set()
                for part in opt.get("parts",[]):branch.update(z["event"] for z in part.get("target",[])+part.get("context",[]) if isinstance(z,dict) and "event" in z)
                option_groups.append(sorted(branch))
            scopes=([sorted(cited)] if cited else [])+option_groups
            coverage=max((event_coverage(ref["evidence_groups"],g) for g in scopes if g),default=None) if valid else None
            t=e=d=None;action=None;reason="semantic review pending; event coverage is not entailment"
            key=i+"/"+str(r.get("method"))
            if run=="frozen-paired-11-v1" and valid and key in JUDGMENTS:
                t,e,d,action,reason=JUDGMENTS[key]
            records.append({"run":run,"row":j,"id":i,"method":r.get("method","replay"),"status":pub["status"],"legacy_hit":r.get("hit"),"legacy_wrong":r.get("wrong",r.get("legacy_wrong")),"reference_compatible":valid,"cited_events":sorted(cited),"conditional_cited_groups":option_groups,"alternative_event_coverage":coverage,"T":t,"E":e,"D":d,"STS":tri(t,e,d),"semantic_action":action,"semantic_reason":reason,"review":"AI_assisted_unblinded" if action else "pending"})
    write("historical-rescore.json",records)
    summary={}
    for m in ("B","F"):
        a=[r for r in records if r["run"]=="frozen-paired-11-v1" and r["method"]==m];assert len(a)==11 and all(r["review"]=="AI_assisted_unblinded" for r in a)
        aa=[r for r in a if refs["Luna20/"+r["id"]]["decision"]=="answer"]
        summary[m]={"n":len(a),"answer_n":len(aa),"main_answer_correct":sum(r["T"]==1 for r in aa),"evidence_pass":sum(r["E"]==1 for r in a),"decision_pass":sum(r["D"]==1 for r in a),"sts_pass":sum(r["STS"]==1 for r in a),"sts_fail":sum(r["STS"]==0 for r in a),"sts_unknown":sum(r["STS"] is None for r in a),"legacy_event_hits":sum(r["legacy_hit"] is True for r in aa)}
    write("summary.json",{"historical_rows":len(records),"compatible_rows":sum(r["reference_compatible"] for r in records),"structural_coverage_rows":sum(r["alternative_event_coverage"] is not None for r in records),"semantic_reviewed_rows":sum(r["review"]!="pending" for r in records),"paired11":summary,"new_api_calls":0})
    assert all(sha(B/f)==v for f,v in files.items())
    write("source-hashes.json",files)
    print(json.dumps(load(H/"summary.json"),ensure_ascii=False))
    print(json.dumps(inventory,ensure_ascii=False))
if __name__=="__main__":main()
