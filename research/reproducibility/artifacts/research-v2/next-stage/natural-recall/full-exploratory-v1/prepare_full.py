from pathlib import Path
import sys,json,hashlib,collections,random
H=Path(__file__).resolve().parent;B=H.parent;ROOT=H.parents[4];P=B/"p0-p2-compact-v1"
sys.path.insert(0,str(P))
from compact import shared_pools,ShortSources,public_packet
from adaptive import pools
from evaluate import load,sha,write as unused
def write(n,x):(H/n).write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
C={"luna-B20":"formal-v1/corpus20.json","luna-B60":"formal-v1/corpus60.json","independent":"p6-v1/independent/corpus.json","sol20":"sol-core-v1/runs/dev/diary-export/F20.json","sol60":"sol-core-v1/runs/dev/diary-export/F60.json"}
def read_inputs():
    for n,path in C.items():
        corpus=load(B/path);assert corpus["synthetic"] is True
        if n.startswith("luna"):
            band=n[-2:];qs=load(B/f"p6-v1/luna/revision/questions{band}.json");labs=load(B/f"p6-v1/luna/revision/labels{band}.json")
        else:
            a=load(B/f"recovery-and-retrieval-v1/recovery/v2/{n}.json")
            a=[x for x in a if x["validation_status"] in {"verified","repaired"} and x["candidate_label"]]
            qs=[{"case_id":x["question_id"],"query_text":x["query_text"],"owner_id":x["owner_id"]} for x in a];labs={x["question_id"]:x["candidate_label"] for x in a}
        yield n,corpus,qs,labs
def main():
    import torch,p6_eval as p6
    from experiments import recall_v3_eval as existing
    from prepare import TemporalRecall
    torch.set_num_threads(4)
    for n in ("p0-p2-compact-v1","frozen-paired-11-v1","answer-decision-frozen-v1","answer-decision-v2-live","answer-decision-v2","adaptive-retrieval-v1","simplified-hybrid-v1","llm-centric-contract-v2","llm-centric-pilot-v1"):
        p=B/n;assert all(sha(p/f)==v for f,v in load(p/"run-manifest.json")["sha256"].items()),n
    source={};refs=load(P/"references.json");out=[];packets={};payloads={};reviews={};model=None
    for n,corpus,qs,labs in read_inputs():
        oldfile=B/f"recovery-and-retrieval-v1/results/v5/{n}/outcomes.json"
        source[str(oldfile.relative_to(B))]=sha(oldfile);source[C[n]]=sha(B/C[n])
        old={r["id"]:r["result"]["ranked_ids"] for r in load(oldfile) if r["method"]=="rrf" and r["mode"]=="B"}
        assert set(old)==set(labs)=={q["case_id"] for q in qs}
        es={e["id"]:e for e in corpus["events"]};ts={t["id"]:t for t in corpus["trips"]};edges={(e["from_id"],e["to_id"]) for e in corpus["edges"]}
        native=None
        for q in qs:
            i=q["case_id"];k=n+"/"+i;o=q["owner_id"];text=q["query_text"];l=labs[i]
            ev=[e for e in es.values() if e["owner_id"]==o];tr=[t for t in ts.values() if t["owner_id"]==o];universe={e["id"] for e in ev}
            assert o.startswith(("FR","PX","DEV")) and set(old[i])<=universe and len(set(old[i]))==len(old[i])
            ranks=old[i];rank_source="archived_complete"
            if set(ranks)!=universe:
                if native is None:
                    if model is None:settings,model=p6._model()
                    native=TemporalRecall(existing._build_search(corpus,settings,model),anchor_limit=5,structured=True,two_stage=True)
                raw,_,_,status=native._hybrid(o,text,ev,filters={});assert status=="ready",status
                ranks=[x[0]["id"] for x in raw];rank_source="native_same_depth"
                if set(ranks)!=universe:
                    saved=native.search.top_k;native.search.top_k=len(ev)
                    try:raw,_,_,status=native._hybrid(o,text,ev,filters={});assert status=="ready"
                    finally:native.search.top_k=saved
                    ranks=[x[0]["id"] for x in raw];rank_source="native_full_depth_sensitivity"
                assert len(ranks)==len(universe) and set(ranks)==universe,(k,len(ranks),len(universe))
            r,a,s=pools(text,ranks,ev,tr);rr,aa,ss=shared_pools(text,ranks,ev,tr);assert r==rr
            src=ShortSources(sorted([es[x] for x in aa],key=lambda e:(e["trip_id"],e["position"])),ts)
            packets[k]={"cohort":n,"id":i,"owner":o,"question":text,"archived_R":old[i][:10],"rank_source":rank_source,"ranked":ranks,"R":r,"A":a,"normalized":aa,"scope":ss}
            payloads[k]=public_packet(text,src,ev,ss)
            g=set(l["answers"]);evidence=set(l.get("evidence",[]));anchors=set(l.get("anchors",[]));paths=l.get("paths",[])
            ids=g|evidence|anchors|set(l.get("alternatives",[]))|{x for p in paths for x in p}
            issues=[]
            if not ids<=universe:issues.append("invalid owner/event reference")
            for path in paths:
                if any((x,y) not in edges for x,y in zip(path,path[1:])):issues.append("missing declared NEXT edge")
            for v in l.get("quotes",[]):
                e=es.get(v.get("event_id"));quote=v.get("quote","")
                if not e or not quote or not any(quote in str(e.get(f,"")) for f in ("notes","place_name","date","time","city","category")):issues.append("nonverbatim reference quote")
            oldkey=("Luna"+n[-2:] if n.startswith("luna") else n)+"/"+i
            prior=refs[oldkey];reviewed=prior["review"]!="pending"
            reviews[k]={"decision":l["decision"],"owner":o,"question":text,"requested_fact":l.get("requested_fact"),"supported_facts":l.get("supported_facts"),"fact":l.get("fact"),"corrected_fact":l.get("corrected_fact"),"clarification":l.get("clarification"),"answers":sorted(g),"anchors":sorted(anchors),"evidence":sorted(evidence),"paths":paths,"reference_audit":issues,"reference_level":"P0_source_reviewed" if reviewed else "inherited_provisional_semantic_facts","answer_values":prior["answer_values"],"evidence_groups":prior["evidence_groups"],"scope":prior["scope"],"source_records":{j:{f:es[j][f] for f in ("notes","place_name","city","date","time","trip_id","position")} for j in ids if j in es}}
            def metric(p):
                p=set(p);return {"target_n":len(g),"target_recalled":len(g&p),"all_targets":bool(g) and g<=p,"anchor_n":len(anchors),"anchor_recalled":len(anchors&p),"evidence_n":len(evidence),"evidence_recalled":len(evidence&p),"all_evidence":bool(evidence) and evidence<=p,"path_n":len(paths),"path_in_packet":sum(set(z)<=p and all((x,y) in edges for x,y in zip(z,z[1:])) for z in paths)}
            out.append({"key":k,"cohort":n,"owner":o,"decision":l["decision"],"audit":issues,"rank_source":rank_source,"metrics":{m:metric(v) for m,v in [("archived_R",old[i][:10]),("R",r),("A",a),("N",aa)]}})
        print(n,len(qs),"prepared",flush=True)
    assert len(out)==212
    # Select fixed decision-stratified live slice, no answer IDs/ranking outcomes used.
    order=[];rng=random.Random(20261202)
    for n in C:
        subset=[x for x in out if x["cohort"]==n and x["key"] not in {"luna-B20/Q007","luna-B20/Q050","luna-B20/Q098"}]
        rng.shuffle(subset);used=set()
        for want in ("answer","answer","nonanswer"):
            eligible=[x for x in subset if x["key"] not in order and x["owner"] not in used and (x["decision"]=="answer")== (want=="answer")]
            if not eligible:eligible=[x for x in subset if x["key"] not in order and x["owner"] not in used]
            if eligible:order.append(eligible[0]["key"]);used.add(eligible[0]["owner"])
    assert len(order)==15
    write("references.json",reviews);write("packets.json",packets);write("payloads.json",payloads);write("retrieval.json",out)
    summary={}
    for n in C:
        rows=[x for x in out if x["cohort"]==n];good=[x for x in rows if not x["audit"]];answer=[x for x in good if x["decision"]=="answer"];rankable=[x for x in good if x["metrics"]["R"]["target_n"]]
        summary[n]={"n":len(rows),"audit_ok":len(good),"decision_counts":dict(collections.Counter(x["decision"] for x in rows)),"answer_n":len(answer),"rankable_n":len(rankable),"rank_sources":dict(collections.Counter(x["rank_source"] for x in rows)),"methods":{m:{"target_full":sum(x["metrics"][m]["all_targets"] for x in rankable),"answer_full":sum(x["metrics"][m]["all_targets"] for x in answer),"target_n":sum(x["metrics"][m]["target_n"] for x in rankable),"target_recalled":sum(x["metrics"][m]["target_recalled"] for x in rankable),"anchor_n":sum(x["metrics"][m]["anchor_n"] for x in good),"anchor_recalled":sum(x["metrics"][m]["anchor_recalled"] for x in good),"evidence_full":sum(x["metrics"][m]["all_evidence"] for x in good),"path_n":sum(x["metrics"][m]["path_n"] for x in good),"path_in_packet":sum(x["metrics"][m]["path_in_packet"] for x in good)} for m in ("archived_R","R","A","N")}}
    write("retrieval-summary.json",summary)
    for n in ("20","60"):
        for f in ("questions","labels"):
            p=f"p6-v1/luna/revision/{f}{n}.json";source[p]=sha(B/p)
    for n in ("independent","sol20","sol60"):
        p=f"recovery-and-retrieval-v1/recovery/v2/{n}.json";source[p]=sha(B/p)
    source["p0-p2-compact-v1/run-manifest.json"]=sha(P/"run-manifest.json")
    write("preflight.json",{"source":source,"code":{f:sha(H/f) for f in ("PROTOCOL.md","prepare_full.py")},"artifacts":{f:sha(H/f) for f in ("references.json","packets.json","payloads.json","retrieval.json","retrieval-summary.json")},"smoke":["luna-B20/Q007","luna-B20/Q050","luna-B20/Q098"],"sample":order})
    print(json.dumps(summary,ensure_ascii=False),flush=True);print("SAMPLE",order,flush=True)
if __name__=="__main__":main()
