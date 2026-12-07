from cpu_executor import *
import time, statistics
IDS=("Q032","Q059","Q002","Q046","Q028")
def main():
    verify()
    for n in ("query-understanding-evidence-v1","query-understanding-paired-v1"):
        p=B/n
        assert all(sha(p/f)==h for f,h in load(p/"run-manifest.json")["sha256"].items()),n
    from experiments import recall_v3_eval as existing
    import p6_eval as p6
    import torch
    torch.set_num_threads(1)
    refs={x["id"]:x for x in lines(B/"query-understanding-v1/reference.jsonl")}
    originals={x["id"]:x["question"] for x in lines(B/"query-understanding-v1/questions.jsonl")}
    qs={q["case_id"]:q for q in load(B/"p6-v1/luna/revision/questions20.json") if q["case_id"] in IDS}
    assert set(qs)==set(IDS) and all(qs[i]["query_text"]==originals[i] for i in IDS)
    corpus=load(B/"formal-v1/corpus20.json");owners={q["owner_id"] for q in qs.values()}
    subset={**corpus,"trips":[t for t in corpus["trips"] if t["owner_id"] in owners],"events":[e for e in corpus["events"] if e["owner_id"] in owners]}
    ids={e["id"] for e in subset["events"]};subset["edges"]=[e for e in corpus["edges"] if e["from_id"] in ids and e["to_id"] in ids]
    settings,model=p6._model();service=existing._build_search(subset,settings,model)
    native=TemporalRecall(service,anchor_limit=K,structured=True,two_stage=True)
    times=[]
    def rank(owner,query,pool):
        t=time.perf_counter()
        if not pool:return []
        raw,_,_,status=native._hybrid(owner,query,pool,filters={})
        times.append((time.perf_counter()-t)*1000)
        if status!="ready":raise RuntimeError("nonempty RRF unavailable "+str(status))
        out=[x[0]["id"] for x in raw]
        assert set(out)<={e["id"] for e in pool}
        return out
    start=time.perf_counter();pilot=Pilot(subset,rank);index_ms=(time.perf_counter()-start)*1000
    write("event-index.json",list(pilot.index.values()))
    rows=[]
    for id in IDS:
        start=time.perf_counter();readings=[]
        for plan in refs[id]["interpretations"]:
            try:readings.append(pilot.execute(qs[id]["owner_id"],canonical(plan)))
            except Exception as e:readings.append(result("execution_error",reason=type(e).__name__+": "+str(e)[:240]))
        sig=[(r["status"],r["ids"],[z.get("facts") for z in r.get("readings",[])]) for r in readings]
        final=readings[0] if readings and all(z==sig[0] for z in sig) else result("needs_clarification",reason="interpretations differ")
        assert all(pilot.engine.events[i]["owner_id"]==qs[id]["owner_id"] for i in final["ids"])
        rows.append({"id":id,"status":final["status"],"ids":final["ids"],"readings":readings,"elapsed_ms":(time.perf_counter()-start)*1000})
        print(id,final["status"],final["ids"],flush=True)
    write("unscored.json",rows)
    labels=load(B/"p6-v1/luna/revision/labels20.json")
    for r in rows:
        gold=labels[r["id"]];r["gold_decision"]=gold["decision"];r["gold_ids"]=gold["answers"]
        r["hit"]=r["status"]=="supported_proposal" and set(r["ids"])==set(gold["answers"]) and bool(gold["answers"])
        r["wrong"]=r["status"]=="supported_proposal" and (not r["hit"] or gold["decision"]!="answer")
    hits=sum(r["hit"] for r in rows);wrong=sum(r["wrong"] for r in rows);errors=sum(r["status"]=="execution_error" for r in rows)
    # No automated claim of complete semantic verification. Gate cannot pass on ID count alone.
    write("results.json",rows)
    s={"n":len(rows),"hits":hits,"wrong":wrong,"errors":errors,"index_events":len(pilot.index),"index_build_ms":index_ms,"rank_calls":len(times),"rank_ms":times,"gate":"fail" if hits<4 or wrong or errors else "requires_semantic_review","d2":"not_run","d3":"not_run","new_api_calls":0}
    write("summary.json",s);print(s,flush=True)
if __name__=="__main__":main()
