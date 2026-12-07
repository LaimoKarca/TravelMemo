"""Snapshot replay using the same local E5/BM25/RRF and typed executor for every parser."""
from pathlib import Path
import sys,json,hashlib,collections,time,os
H=Path(__file__).resolve().parent; BASE=H.parent; ROOT=H.parents[4]; V1=BASE/"query-understanding-v1"; RUN=BASE/"query-understanding-v1-experiment"
sys.path[:0]=[str(ROOT),str(BASE/"p6-v1")]
os.environ["HF_HUB_OFFLINE"]="1";os.environ["TRANSFORMERS_OFFLINE"]="1"
from typed_executor import Engine,canonical,semantic_text,norm,ROLES
from backend.temporal_recall import TemporalRecall
def lines(p):return [json.loads(x) for x in p.read_text(encoding="utf-8-sig").splitlines() if x.strip()]
def load(p):return json.loads(p.read_text(encoding="utf-8-sig"))
def write(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def check():
    import subprocess
    subprocess.run([sys.executable,str(V1/"verify.py")],check=True)
    for f,h in load(RUN/"run-manifest.json")["sha256"].items():
        assert sha(RUN/f)==h,f
def sig(r):
    # Conservative canonical equality; not human semantic adjudication.
    c=sorted((x["role"],x["field"],x["op"],str(sorted(map(semantic_text,x["value"]))) if isinstance(x["value"],list) else semantic_text(x["value"]),x["certainty"],x.get("binding") or "") for x in r.get("conditions",[]))
    return dict(intent=r.get("intent"),answer_unit=r.get("answer_unit"),projection=r["projection"],operator=r["relation"]["operator"],scope=r["relation"]["scope"],quantifier=r["quantifier"],roles={k:sorted(map(semantic_text,r[k])) for k in ROLES if k!="background"},conditions=c,refs={k:r.get(k) for k in ("ordinal","ordinal_basis","anchor_ref","target_ref","scope_ref","relation_subject","visit_count","exclude_same_event","exclude_same_place") if r.get(k) is not None})
def audit(questions,plans):
    out=[]
    for q in questions:
        id=q["id"];refs=plans[id,"Q0"]
        for m in ("Q1","Q2","Q3","Q4"):
            pred=plans[id,m]
            pairs=[]
            for i,p in enumerate(pred):
                for j,r in enumerate(refs):
                    x,y=[sig(z) for z in p["requests"]],[sig(z) for z in r["requests"]]
                    diffs=[]
                    for k,(a,b) in enumerate(zip(x,y)):
                        for key in b:
                            if a[key]!=b[key]:diffs.append({"request":k+1,"field":key,"prediction":a[key],"reference":b[key]})
                    if len(x)!=len(y):diffs.append({"field":"request_count","prediction":len(x),"reference":len(y)})
                    pairs.append((len(diffs),i,j,diffs))
            best=min(pairs,key=lambda x:x[:3]) if pairs else (1,None,None,[{"field":"no_plan"}])
            out.append({"id":id,"method":m,"canonical_equal":best[0]==0,"pair":best[1:3],"differences":best[3],"status":"canonical_equal" if best[0]==0 else "requires_semantic_adjudication"})
    write(H/"semantic-differences.json",out)
    summary={m:{"canonical_equal":sum(x["canonical_equal"] for x in out if x["method"]==m),"remaining_review":sum(not x["canonical_equal"] for x in out if x["method"]==m)} for m in ("Q1","Q2","Q3","Q4")}
    write(H/"semantic-summary.json",summary);print("canonical",summary,flush=True)
def main():
    check()
    questions=lines(V1/"questions.jsonl"); qs={q["id"]:q["question"] for q in questions}
    plans={(x["id"],"Q0"):[canonical(p) for p in x["interpretations"]] for x in lines(V1/"reference.jsonl")}
    for x in lines(RUN/"q1.jsonl")+lines(RUN/"model.jsonl"):
        plans[x["id"],x["method"]]=[canonical(p) for p in x["output"]["interpretations"]] if x["status"]=="success" else []
    write(H/"normalized-plans.json",[{"id":id,"method":m,"plans":p} for (id,m),p in plans.items()])
    audit(questions,plans)
    if "--audit-only" in sys.argv:return
    if (H/"results.json").exists():raise SystemExit("existing results")
    # Fixed method before reading retrieval labels.
    write(H/"protocol.json",{"version":"v2-pilot","source_manifests":[sha(V1/"manifest.json"),sha(RUN/"run-manifest.json")],"code":{p.name:sha(p) for p in (H/"typed_executor.py",Path(__file__))},"native_code":{n:sha(ROOT/"backend"/n) for n in ("temporal_recall.py","retrieval.py","search_store.py","embedding.py")},"k":5,"hop_limit":8,"methods":["Q0","Q1","Q2","Q3","Q4"],"mode":"first turn only, same typed executor, frozen question-only plans, conservative literal evidence, no new model calls","join":"exact original question and case_id; no changed/missing rows","gold":"read after executions saved"})
    import torch
    import p6_eval as p6
    from experiments import recall_v3_eval as existing
    torch.set_num_threads(2);settings,model=p6._model()
    rows=[]
    for band in (20,60):
        corpus=load(BASE/f"formal-v1/corpus{band}.json")
        source=load(BASE/f"p6-v1/luna/revision/questions{band}.json")
        matched=[x for x in source if x["case_id"] in qs and x["query_text"]==qs[x["case_id"]]]
        service=existing._build_search(corpus,settings,model); native=TemporalRecall(service,anchor_limit=5,structured=True,two_stage=True)
        def rank(owner,text,events):
            a,_,_,status=native._hybrid(owner,text,events,filters={})
            if status!="ready":raise RuntimeError("E5 ranking unavailable: "+str(status))
            return [x[0]["id"] for x in a]
        engine=Engine(corpus,rank)
        for q in matched:
            id=q["case_id"];owner=q["owner_id"]
            for m in ("Q0","Q1","Q2","Q3","Q4"):
                start=time.perf_counter()
                try:res=engine.execute(owner,plans[id,m])
                except Exception as e:res={"status":"execution_error","ids":[],"candidates":[],"error":type(e).__name__+": "+str(e)[:250]}
                assert all(engine.events[i]["owner_id"]==owner for i in res["ids"]+res["candidates"])
                rows.append({"band":band,"id":id,"method":m,"owner":owner,"result":res,"elapsed_ms":(time.perf_counter()-start)*1000})
            print(band,id,flush=True)
        write(H/"unscored-results.json",rows)
    # Scoring only, after all executions.
    labels={b:load(BASE/f"p6-v1/luna/revision/labels{b}.json") for b in (20,60)}
    for x in rows:
        label=labels[x["band"]][x["id"]];r=x["result"]; g=set(label["answers"]);pred=set(r["ids"])
        x["score"]={"has_target":bool(g),"gold_decision":label["decision"],"target_set_hit":bool(g and r["status"]=="answered" and pred==g),"candidate_hit":bool(g.intersection(r["candidates"])),"unsupported_answer_proxy":r["status"]=="answered" and (label["decision"] in {"clarify","insufficient","correct_premise"} or pred!=g)}
    write(H/"results.json",rows)
    summary={}
    for b in (20,60):
        summary[b]={}
        for m in ("Q0","Q1","Q2","Q3","Q4"):
            z=[x for x in rows if x["band"]==b and x["method"]==m]
            summary[b][m]={"n":len(z),"targets":sum(x["score"]["has_target"] for x in z),"statuses":dict(collections.Counter(x["result"]["status"] for x in z)),"target_set_hit":sum(x["score"]["target_set_hit"] for x in z),"candidate_hit":sum(x["score"]["candidate_hit"] for x in z),"unsupported_answer_proxy":sum(x["score"]["unsupported_answer_proxy"] for x in z)}
    write(H/"summary.json",summary);print(json.dumps(summary,ensure_ascii=False),flush=True)
if __name__=="__main__":main()
