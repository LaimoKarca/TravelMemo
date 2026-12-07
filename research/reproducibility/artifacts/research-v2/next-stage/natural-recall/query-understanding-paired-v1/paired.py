"""Full paired replay, fixed frozen plans and v3 executor. No new paid requests."""
from pathlib import Path
import sys,json,collections,hashlib,time,statistics,os
H=Path(__file__).resolve().parent; B=H.parent; OLD=B/"query-understanding-evidence-v1"
sys.path.insert(0,str(OLD))
from prepare import Engine,TemporalRecall,K,HOPS,eligible,packet_row,verify,load,lines,sha
from contract import guarded_compile
from evidence_executor import execute
import evidence_executor as ev
def write(n,v):(H/n).write_text(json.dumps(v,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def check():
    verify()
    for f,h in load(OLD/"run-manifest.json")["sha256"].items():assert sha(OLD/f)==h,f
    assert len(load(OLD/"contract-audit.json"))==150
def main():
    check()
    import torch,p6_eval as p6
    from experiments import recall_v3_eval as existing
    torch.set_num_threads(2)
    audit=load(OLD/"contract-audit.json")
    questions={q["id"]:q["question"] for q in lines(B/"query-understanding-v1/questions.jsonl")}
    write("protocol.json",{"source":sha(OLD/"run-manifest.json"),"runner":sha(Path(__file__)),"mode":"frozen v3 local_only; no AI review cache; raw/normalized paired","k":K,"hops":HOPS,"bands":[20,60],"methods":["Q0","Q1","Q2","Q3","Q4"],"join":"exact case_id and original query; no new labels","model_calls":0})
    settings,model=p6._model();outputs=[];joins=[];packets=[]
    for band in (20,60):
        qs={q["case_id"]:q for q in load(B/f"p6-v1/luna/revision/questions{band}.json") if q["case_id"] in questions}
        matched={i:q for i,q in qs.items() if q["query_text"]==questions[i]}
        joins.append({"band":band,"matched":sorted(matched),"changed":sorted(set(qs)-set(matched)),"missing":sorted(set(questions)-set(qs))})
        assert len(matched)==21
        corpus=load(B/f"formal-v1/corpus{band}.json");owners={q["owner_id"] for q in matched.values()}
        subset={**corpus,"trips":[t for t in corpus["trips"] if t["owner_id"] in owners],"events":[e for e in corpus["events"] if e["owner_id"] in owners]}
        ids={e["id"] for e in subset["events"]};subset["edges"]=[e for e in corpus["edges"] if e["from_id"] in ids and e["to_id"] in ids]
        service=existing._build_search(subset,settings,model)
        native=TemporalRecall(service,anchor_limit=K,structured=True,two_stage=True);engine=Engine(subset,lambda *x:[],K,HOPS)
        rank_cache={}
        def build(q,r,ix):
            c=guarded_compile(r)
            if "unsupported" in c:return None,c["unsupported"]
            owner=q["owner_id"];atoms=c["atoms"];op=c["op"];role="target" if op=="NONE" else "anchor"
            pool=[e for e in subset["events"] if e["owner_id"]==owner and eligible(e,atoms,role,engine)]
            cues=r.get(role,[])+[str(a["value"]) for a in atoms if a["role"]==role and a.get("field") not in {"date","time_of_day","trip_day","city"}]
            t=" ".join(dict.fromkeys(cues));key=(owner,t,tuple(e["id"] for e in pool))
            if not pool:ranked=[];status="empty_pool"
            elif not t.strip():ranked=[e["id"] for e in pool];status="ordered_without_query"
            else:
                if key not in rank_cache:
                    raw,_,_,status=native._hybrid(owner,t,pool,filters={})
                    if status!="ready":raise RuntimeError("nonempty E5 ranking unavailable "+str(status))
                    rank_cache[key]=[x[0]["id"] for x in raw]
                ranked=rank_cache[key];status="ready"
            assert set(ranked)<={e["id"] for e in pool}
            first=[engine.events[i] for i in ranked[:K]];branches=[]
            for a in first if role=="anchor" else []:
                seq=engine.by_trip[a["trip_id"]];rev=op in {"BEFORE","PREVIOUS"}
                candidates=[e for e in (list(reversed(seq)) if rev else seq) if (e["position"]<a["position"] if rev else e["position"]>a["position"])]
                if op in {"NEXT","PREVIOUS"}:candidates=candidates[:1]
                if c["scope"]=="same_day":candidates=[e for e in candidates if e["date"]==a["date"]]
                branches.append({"anchor":a["id"],"truncated":len(candidates)>HOPS,"targets":[{"record":packet_row(e,atoms,"target",engine),"path":engine.path(a,e)} for e in candidates[:HOPS]]})
            return {"case":q["case_id"],"reading":ix,"question":q["query_text"],"owner":owner,"compiled":c,"first_role":role,"first_pool":len(pool),"ranked_ids":ranked,"rank_status":status,"first":[packet_row(e,atoms,role,engine) for e in first],"branches":branches},None
        for row in audit:
            id=row["id"];m=row["method"]
            if id not in matched:continue
            for mode in (("raw",) if m=="Q0" else ("raw","normalized")):
                start=time.perf_counter();readings=[];pack=[]
                for ix,p in enumerate(row[mode]):
                    if len(p["requests"])!=1:readings.append({"status":"unsupported","ids":[],"reason":"compound"});pack.append(None);continue
                    try:
                        packet,reason=build(matched[id],p["requests"][0],ix)
                        pack.append(packet)
                        readings.append(execute(packet,{},"local_only") if packet else {"status":"unsupported","ids":[],"reason":reason})
                    except Exception as e:
                        if len(pack)<len(readings)+1:pack.append(None)
                        readings.append({"status":"execution_error","ids":[],"reason":type(e).__name__+": "+str(e)[:180]})
                sig=[(x["status"],sorted(x["ids"]),x.get("facts",{})) for x in readings]
                final=readings[0] if readings and all(x==sig[0] for x in sig) else {"status":"needs_clarification" if readings else "unsupported","ids":[],"reason":"interpretations differ or no plan"}
                assert all(engine.events[i]["owner_id"]==matched[id]["owner_id"] for i in final["ids"])
                key={"band":band,"case":id,"method":m,"mode":mode}
                outputs.append({**key,"status":final["status"],"ids":final["ids"],"readings":readings,"elapsed_ms":(time.perf_counter()-start)*1000})
                packets.append({**key,"packets":pack})
            print(band,id,m,flush=True)
        write("unscored-results.json",outputs);write("packets.json",packets);write("joins.json",joins)
    assert len(outputs)==378
    write("packet-seal.json",{"sha256":sha(H/"packets.json"),"source":sha(OLD/"run-manifest.json")})
    score(outputs,"local")
def score(outputs,name):
    labels={b:load(B/f"p6-v1/luna/revision/labels{b}.json") for b in (20,60)}
    for x in outputs:
        label=labels[x["band"]][x["case"]];g=set(label["answers"]);proposal=x["status"]=="supported_proposal"
        x["has_target"]=bool(g);x["decision"]=label["decision"];x["hit"]=bool(proposal and g and set(x["ids"])==g)
        x["wrong"]=proposal and (not x["hit"] or label["decision"]!="answer")
    write(name+"-results.json",outputs)
    summary={}
    for b in (20,60):
        summary[str(b)]={}
        for m in ("Q0","Q1","Q2","Q3","Q4"):
            summary[str(b)][m]={}
            for mode in (("raw",) if m=="Q0" else ("raw","normalized")):
                a=[x for x in outputs if x["band"]==b and x["method"]==m and x["mode"]==mode]
                summary[str(b)][m][mode]={"n":len(a),"targets":sum(x["has_target"] for x in a),"hit":sum(x["hit"] for x in a),"wrong":sum(x["wrong"] for x in a),"statuses":dict(collections.Counter(x["status"] for x in a)),"errors":sum(any(r["status"]=="execution_error" for r in x["readings"]) for x in a),"median_ms":round(statistics.median(x["elapsed_ms"] for x in a),2)}
    write(name+"-summary.json",summary);print(json.dumps(summary,ensure_ascii=False),flush=True)
if __name__=="__main__":main()
