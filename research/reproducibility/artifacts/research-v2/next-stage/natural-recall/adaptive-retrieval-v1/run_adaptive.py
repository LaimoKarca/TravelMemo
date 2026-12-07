from adaptive import *
import hybrid as old
import argparse,time,statistics
H=Path(__file__).resolve().parent;B=H.parent;PREV=B/"simplified-hybrid-v1";ROOT=H.parents[4];old.H=H
IDS=("Q024","Q054","Q070","Q097","Q003","Q025","Q090","Q046")
def write(n,x):(H/n).write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def subset(c,owners):
    es=[e for e in c["events"] if e["owner_id"] in owners];ids={e["id"] for e in es}
    return {**c,"events":es,"trips":[t for t in c["trips"] if t["owner_id"] in owners],"edges":[e for e in c["edges"] if e["from_id"] in ids and e["to_id"] in ids]}
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--run-metered",action="store_true");args=ap.parse_args()
    verify()
    for n in ("simplified-hybrid-v1","llm-centric-contract-v2","llm-centric-pilot-v1","cpu-first-pilot-v1"):
        p=B/n;assert all(sha(p/f)==h for f,h in load(p/"run-manifest.json")["sha256"].items()),n
    qs={q["case_id"]:q for q in load(B/"p6-v1/luna/revision/questions20.json") if q["case_id"] in IDS}
    original={x["id"]:x["question"] for x in lines(B/"query-understanding-v1/questions.jsonl")}
    assert set(qs)==set(IDS) and all(qs[i]["query_text"]==original[i] for i in IDS)
    c=load(B/"formal-v1/corpus20.json");assert c["synthetic"] is True
    owners={q["owner_id"] for q in qs.values()};assert all(o.startswith("FR") for o in owners)
    c=subset(c,owners)
    from experiments import recall_v3_eval as existing
    from prepare import TemporalRecall
    import torch,p6_eval as p6
    torch.set_num_threads(1)
    settings,model=p6._model();native=TemporalRecall(existing._build_search(c,settings,model),anchor_limit=5,structured=True,two_stage=True)
    def rank(o,q,es):
        raw,_,_,status=native._hybrid(o,q,es,filters={})
        assert status=="ready",status
        ids=[x[0]["id"] for x in raw];assert len(ids)==len(es) and set(ids)=={e["id"] for e in es}
        return ids
    engine=Engine(c,rank,5,8);packets={}
    for id in IDS:
        q=original[id];owner=qs[id]["owner_id"];es=[e for e in c["events"] if e["owner_id"]==owner];ts=[t for t in c["trips"] if t["owner_id"]==owner];assert len(es)==20
        t=time.perf_counter();r=rank(owner,q,es);rr,aa,scope=pools(q,r,es,ts);ms=(time.perf_counter()-t)*1000
        packets[id]={"owner":owner,"question":q,"ranked":r,"R":rr,"A":aa,"scope":scope,"ms":ms}
    stable=lambda x:{i:{k:v for k,v in p.items() if k!="ms"} for i,p in x.items()}
    if (H/"packets.json").exists():assert stable(load(H/"packets.json"))==stable(packets)
    else:write("packets.json",packets)
    pre={"source":sha(PREV/"run-manifest.json"),"packets":sha(H/"packets.json"),"corpus":sha(B/"formal-v1/corpus20.json"),"code":{n:sha(H/n) for n in ("adaptive.py","run_adaptive.py","PROTOCOL.md","test_adaptive.py")}}
    if (H/"preflight.json").exists():assert load(H/"preflight.json")==pre
    else:write("preflight.json",pre)
    if not args.run_metered:
        print([(id,len(p["scope"]["reserved"]),len(set(p["A"])&set(p["R"])),p["scope"]["dates"]) for id,p in packets.items()],flush=True);return
    if (H/"calls.jsonl").exists() or (H/"usage.jsonl").exists():raise SystemExit("already run")
    s=Settings(_env_file=ROOT/".env");assert s.openai_api_key
    ledger=ResearchBudget(H/"usage.jsonl","0.50",input_rate="0.14",output_rate="0.55",max_requests=16,max_input_tokens=40000,stop_on_unknown_usage=True)
    api=Provider(ledger,s.openai_api_key);rows=[]
    for id,p in packets.items():
        q=p["question"];owner=p["owner"];es=[e for e in c["events"] if e["owner_id"]==owner]
        cache={}
        for method in ("R","A"):
            src=ShortSources(sorted([engine.events[i] for i in p[method]],key=lambda e:(e["trip_id"],e["position"])),engine.trips)
            payload=public_packet(q,src,es,p["scope"]);key=json.dumps(payload,sort_keys=True,ensure_ascii=False)
            reused=key in cache
            try:
                if reused:obj=cache[key]
                else:obj=api.call(id+"/"+method,PROMPT,payload,Response,2500);cache[key]=obj
                r=check_response(obj,q,src,engine,owner);r["model_output"]=obj.model_dump()
            except Exception as e:r=result("execution_error",reason=type(e).__name__,detail=str(e)[:200] if isinstance(e,(ValueError,KeyError,AssertionError,TypeError)) else "")
            rows.append({"id":id,"method":method,"reused":reused,**r});print(id,method,r["status"],r["ids"],"shared" if reused else "",flush=True)
        write("unscored.json",rows)
        if ledger.halted:break
    labels=load(B/"p6-v1/luna/revision/labels20.json")
    for r in rows:
        l=labels[r["id"]];g=set(l["answers"]);r["gold_ids"]=sorted(g);r["gold_decision"]=l["decision"]
        r["hit"]=l["decision"]=="answer" and r["status"]=="supported_proposal" and bool(g) and set(r["ids"])==g
        r["wrong"]=r["status"]=="supported_proposal" and not r["hit"]
        r["safe_stop"]=l["decision"]!="answer" and r["status"] in {"needs_clarification","insufficient_evidence","missing_fact"}
        r["candidate_recall"]=sorted(g&set(packets[r["id"]][r["method"]]))
    write("results.json",rows)
    summary={}
    for m in ("R","A"):
        a=[r for r in rows if r["method"]==m and r["id"]!="Q046"]
        summary[m]={"n":len(a),"answer_n":sum(r["gold_decision"]=="answer" for r in a),"hits":sum(r["hit"] for r in a),"wrong":sum(r["wrong"] for r in a),"safe_stop":sum(r["safe_stop"] for r in a),"statuses":dict(collections.Counter(r["status"] for r in a))}
    write("summary.json",{"methods":summary,"usage":ledger.summary(),"gate":"requires_semantic_review","d2":"not_run"});print(summary,flush=True)
if __name__=="__main__":main()
