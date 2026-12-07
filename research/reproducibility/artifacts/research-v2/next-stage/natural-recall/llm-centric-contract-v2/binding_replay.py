"""Post-hoc deterministic binding repair; replay frozen model outputs, zero API calls."""
from contract_v2 import *
from hybrid import load,lines,sha,verify,IDS
import collections
class BoundHybrid(HybridV2):
    def execute_request(self,owner,c,previous):
        self.active_op=c["op"]
        try:return super().execute_request(owner,c,previous)
        finally:self.active_op=None
    def evaluate(self,e,atoms,role):
        # Parent selects visit_1/visit_2 subsets and replaces next_day with a concrete
        # date. Remove the consumed binding ONLY for resolved metadata checks.
        if self.active_op=="MULTI_VISIT":
            aa=[]
            for a in atoms:
                if a.get("binding") in {"visit_1","visit_2"} and a.get("field") in {"date","time_of_day","city","trip_day"} and a.get("op") in {"eq","partial","semantic"}:
                    aa.append({k:v for k,v in a.items() if k!="binding"})
                else:aa.append(a)
            out=super().evaluate(e,aa,role)
            for item,orig in zip(out["items"],[a for a in atoms if a["role"] in {role,"scope"}]):
                item["atom"]=orig
            return out
        return super().evaluate(e,atoms,role)
def main():
    corpus=load(B/"formal-v1/corpus20.json");assert corpus["synthetic"] is True
    qs={q["case_id"]:q for q in load(B/"p6-v1/luna/revision/questions20.json") if q["case_id"] in IDS}
    owners={q["owner_id"] for q in qs.values()}
    subset={**corpus,"trips":[t for t in corpus["trips"] if t["owner_id"] in owners],"events":[e for e in corpus["events"] if e["owner_id"] in owners]}
    ids={e["id"] for e in subset["events"]};subset["edges"]=[e for e in corpus["edges"] if e["from_id"] in ids and e["to_id"] in ids]
    old=load(H/"unscored.json");calls={x["label"]:x for x in lines(H/"calls.jsonl")}
    from experiments import recall_v3_eval as existing
    from prepare import TemporalRecall
    import torch,p6_eval as p6
    torch.set_num_threads(1)
    settings,model=p6._model();native=TemporalRecall(existing._build_search(subset,settings,model),anchor_limit=5,structured=True,two_stage=True)
    def rank(owner,q,pool):
        if not pool:return []
        raw,_,_,status=native._hybrid(owner,q,pool,filters={})
        assert status=="ready"
        return [x[0]["id"] for x in raw]
    results=[]
    for r in old:
        if r["method"] not in {"L1","L2"}:continue
        # Only replay plans using MULTI_VISIT, no new parsing or grounding.
        plans=[p["plan"] for p in r["normalized"]]
        if not any(z["relation"]["operator"]=="MULTI_VISIT" for p in plans for z in p["requests"]):continue
        owner=qs[r["id"]]["owner_id"];events=[e for e in subset["events"] if e["owner_id"]==owner];src=Sources(events)
        norm,reqs,atoms,rev=prepare_plans(plans);q=qs[r["id"]]["query_text"]
        frozen=calls[r["id"]+"/"+r["method"]]
        assert frozen["status"]=="success"
        # Compare the exact model-visible packet; compiler alias logs may differ but not evidence inputs.
        assert packet(q,reqs,atoms,src)==frozen["input"],"frozen packet mismatch"
        pilot=BoundHybrid(subset,rank,reqs,atoms,rev,{},{});evs,proj,issues,reject=accept(Grounding(**frozen["output"]),q,reqs,atoms,src,pilot.engine)
        pilot.evidence=evs;pilot.projections=proj
        x=pilot.run(owner,norm,issues)
        results.append({"id":r["id"],"method":r["method"],"old_status":r["status"],**x})
    (H/"binding-unscored.json").write_text(json.dumps(results,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    labels=load(B/"p6-v1/luna/revision/labels20.json")
    for x in results:
        g=set(labels[x["id"]]["answers"]);x["hit"]=x["status"]=="supported_proposal" and set(x["ids"])==g
    (H/"binding-results.json").write_text(json.dumps(results,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print([(x["id"],x["method"],x["old_status"],x["status"],x["ids"],x["hit"]) for x in results],flush=True)
if __name__=="__main__":main()
