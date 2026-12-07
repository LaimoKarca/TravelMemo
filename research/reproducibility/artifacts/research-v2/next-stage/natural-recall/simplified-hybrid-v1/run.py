from simple import *
from run_v2 import GROUND,PARSE
from binding_replay import BoundHybrid
import hybrid as old
old.H=H
import argparse,time,statistics
def subset_corpus(c,ids):
    es=[e for e in c["events"] if e["id"] in ids];ts={e["trip_id"] for e in es}
    return {**c,"events":es,"trips":[t for t in c["trips"] if t["id"] in ts],"edges":[e for e in c["edges"] if e["from_id"] in ids and e["to_id"] in ids]}
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--run-metered",action="store_true");args=ap.parse_args()
    verify()
    for n in ("llm-centric-contract-v2","llm-centric-pilot-v1","cpu-first-pilot-v1"):
        p=B/n;assert all(sha(p/f)==h for f,h in load(p/"run-manifest.json")["sha256"].items()),n
    qs={q["case_id"]:q for q in load(B/"p6-v1/luna/revision/questions20.json") if q["case_id"] in IDS}
    original={x["id"]:x["question"] for x in lines(B/"query-understanding-v1/questions.jsonl")}
    assert set(qs)==set(IDS) and all(qs[i]["query_text"]==original[i] for i in IDS)
    c=load(B/"formal-v1/corpus20.json");assert c["synthetic"] is True
    owners={q["owner_id"] for q in qs.values()};assert all(o.startswith("FR") for o in owners)
    c=subset_corpus(c,{e["id"] for e in c["events"] if e["owner_id"] in owners});assert len(c["events"])==100
    from experiments import recall_v3_eval as existing
    from prepare import TemporalRecall,eligible
    import torch,p6_eval as p6
    torch.set_num_threads(1)
    settings,model=p6._model();native=TemporalRecall(existing._build_search(c,settings,model),anchor_limit=5,structured=True,two_stage=True)
    ranks={}
    def rank(owner,q,pool):
        if not pool:return []
        key=(owner,q,tuple(e["id"] for e in pool))
        if key not in ranks:
            raw,_,_,status=native._hybrid(owner,q,pool,filters={})
            if status!="ready":raise RuntimeError("RRF unavailable")
            ranks[key]=[x[0]["id"] for x in raw]
            assert set(ranks[key])<={e["id"] for e in pool}
        return ranks[key]
    engine=Engine(c,rank,5,8);packets={}
    for id in IDS:
        q=original[id];o=qs[id]["owner_id"];events=[e for e in c["events"] if e["owner_id"]==o];assert len(events)==20
        t=time.perf_counter();r=rank(o,q,events);rr,gg,reach=make_pools(r,events,engine.edges);ms=(time.perf_counter()-t)*1000
        packets[id]={"owner":o,"question":q,"ranked":r,"R":rr,"G":gg,"reach":reach,"retrieval_ms":ms}
    if (H/"packets.json").exists():assert all({k:v for k,v in p.items() if k!="retrieval_ms"}=={k:v for k,v in load(H/"packets.json")[id].items() if k!="retrieval_ms"} for id,p in packets.items()),"candidate drift"
    else:write("packets.json",packets)
    write("preflight.json",{"source":sha(OLD/"run-manifest.json"),"corpus":sha(B/"formal-v1/corpus20.json"),"packets":sha(H/"packets.json"),"runner":sha(Path(__file__)),"simple":sha(H/"simple.py")})
    if not args.run_metered:return
    if (H/"calls.jsonl").exists() or (H/"usage.jsonl").exists():raise SystemExit("existing run; no retry")
    s=Settings(_env_file=ROOT/".env");assert s.openai_api_key
    ledger=ResearchBudget(H/"usage.jsonl","0.50",input_rate="0.14",output_rate="0.55",max_requests=20,max_input_tokens=40000,stop_on_unknown_usage=True)
    api=Provider(ledger,s.openai_api_key);rows=[]
    def source_for(ids):
        return Sources(sorted([engine.events[i] for i in ids],key=lambda e:(e["trip_id"],e["position"])))
    for id,p in packets.items():
        owner=p["owner"];q=p["question"];srcg=source_for(p["G"])
        for method,src in [("SR",source_for(p["R"])),("SG",srcg)]:
            try:
                obj=api.call(id+"/"+method,PROMPT,{"question":q,"events":compact(src)},Response,2500)
                r=checked(obj,q,src,engine,owner);r["model_output"]=obj.model_dump()
            except Exception as e:r=result("execution_error",reason=type(e).__name__,detail=str(e)[:150] if isinstance(e,(ValueError,KeyError,AssertionError)) else "")
            rows.append({"id":id,"method":method,**r});print(id,method,r["status"],r["ids"],flush=True)
        try:
            parsed=api.call(id+"/parse",PARSE,q,Output,1800);validate(q,parsed,"Q4")
            plans=[canonical(x) for x in parsed.model_dump(exclude_none=True)["interpretations"]]
            norm,reqs,atoms,rev=prepare_plans(plans)
            obj=api.call(id+"/TG",GROUND,packet(q,reqs,atoms,srcg),Grounding,6000)
            pilot=BoundHybrid(subset_corpus(c,set(p["G"])),rank,reqs,atoms,rev,{},{});evidence,proj,issues,rejected=accept(obj,q,reqs,atoms,srcg,pilot.engine)
            pilot.evidence=evidence;pilot.projections=proj
            r=pilot.run(owner,norm,issues)
            # Never represent bounded set as complete whole-owner scope.
            gaps=[]
            for rid,z in reqs.items():
                z=z["compiled"]
                if not z or z["op"]=="MULTI_VISIT" or z["quantifier"]!="all":continue
                if any(eligible(e,z["atoms"],"target",engine) for e in engine.events.values() if e["owner_id"]==owner and e["id"] not in p["G"]):gaps.append(rid)
            if gaps and r["status"]=="supported_proposal":r=result("needs_clarification",reason="declared collection outside packet",located=r["ids"],readings=r["readings"])
            r.update(plans=plans,rejected=rejected,collection_gaps=gaps)
        except Exception as e:r=result("execution_error",reason=type(e).__name__,detail=str(e)[:150] if isinstance(e,(ValueError,KeyError,AssertionError)) else "")
        rows.append({"id":id,"method":"TG",**r});print(id,"TG",r["status"],r["ids"],flush=True)
        write("unscored.json",rows)
        if ledger.halted:break
    labels=load(B/"p6-v1/luna/revision/labels20.json")
    for r in rows:
        g=set(labels[r["id"]]["answers"]);r["gold_ids"]=sorted(g);r["hit"]=r["status"]=="supported_proposal" and bool(g) and set(r["ids"])==g;r["wrong"]=r["status"]=="supported_proposal" and (not r["hit"] or labels[r["id"]]["decision"]!="answer")
    write("results.json",rows)
    cov=[]
    for id,p in packets.items():
        g=set(labels[id]["answers"])
        cov.append({"id":id,"gold":sorted(g),"R":sorted(g&set(p["R"])),"G":sorted(g&set(p["G"])),"overlap":len(set(p["R"])&set(p["G"]))})
    write("candidate-coverage.json",cov)
    summary={m:{"n":sum(x["method"]==m for x in rows),"hits":sum(x["method"]==m and x["hit"] for x in rows),"wrong":sum(x["method"]==m and x["wrong"] for x in rows),"statuses":dict(collections.Counter(x["status"] for x in rows if x["method"]==m))} for m in ("SR","SG","TG")}
    write("summary.json",{"methods":summary,"usage":ledger.summary(),"gate":"requires_semantic_review_or_no_go","d2":"not_run"});print(summary,flush=True)
if __name__=="__main__":main()
