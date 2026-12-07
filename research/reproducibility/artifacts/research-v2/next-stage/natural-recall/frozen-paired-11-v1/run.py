from pathlib import Path
import sys,json,hashlib,collections,argparse,time
H=Path(__file__).resolve().parent;B=H.parent;ROOT=H.parents[4];F=B/"answer-decision-frozen-v1"
sys.path.insert(0,str(F))
from interface import DecisionV2,decide_frozen,PROMPT,ShortSources
from adaptive import pools,public_packet,check_response,Response,PROMPT as BP
from simple import Engine,result
import hybrid as provider
from hybrid import Provider,Settings,ResearchBudget
provider.H=H
IDS=("Q007","Q012","Q017","Q036","Q030","Q055","Q098","Q031","Q056","Q050","Q062")
EXPECTED={i:"answer" for i in IDS[:7]}|{"Q031":"clarify","Q056":"clarify","Q050":"correct_premise","Q062":"insufficient"}
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def load(p):return json.loads(p.read_text(encoding="utf-8"))
def write(n,x):
    p=H/n;t=p.with_suffix(p.suffix+".tmp");t.write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8");t.replace(p)
def main():
    ap=argparse.ArgumentParser();ap.add_argument("--run-metered",action="store_true");a=ap.parse_args()
    for n in ("answer-decision-frozen-v1","answer-decision-v2-live","answer-decision-v2","adaptive-retrieval-v1","simplified-hybrid-v1","llm-centric-contract-v2","llm-centric-pilot-v1"):
        p=B/n;assert all(sha(p/f)==v for f,v in load(p/"run-manifest.json")["sha256"].items()),n
    assert not set(IDS)&set(load(B/"answer-decision-v1/packets.json"))
    assert not set(IDS)&set(load(B/"simplified-hybrid-v1/packets.json"))
    qs={q["case_id"]:q for q in load(B/"p6-v1/luna/revision/questions20.json") if q["case_id"] in IDS};assert set(qs)==set(IDS)
    c=load(B/"formal-v1/corpus20.json");assert c["synthetic"] is True
    owners={q["owner_id"] for q in qs.values()};assert all(o.startswith("FR") for o in owners) and len(owners)==11
    es=[e for e in c["events"] if e["owner_id"] in owners];eids={e["id"] for e in es}
    c={**c,"events":es,"trips":[t for t in c["trips"] if t["owner_id"] in owners],"edges":[e for e in c["edges"] if e["from_id"] in eids and e["to_id"] in eids]}
    from experiments import recall_v3_eval as existing
    from prepare import TemporalRecall
    import torch,p6_eval as p6
    torch.set_num_threads(1)
    settings,model=p6._model();native=TemporalRecall(existing._build_search(c,settings,model),anchor_limit=5,structured=True,two_stage=True)
    def rank(o,q,ev):
        raw,_,_,status=native._hybrid(o,q,ev,filters={});assert status=="ready",status
        r=[x[0]["id"] for x in raw];assert len(r)==len(ev) and set(r)=={e["id"] for e in ev};return r
    engine=Engine(c,rank,5,8);packets={};payloads={};sources={}
    for i in IDS:
        q=qs[i]["query_text"];o=qs[i]["owner_id"];ev=[e for e in es if e["owner_id"]==o];ts=[t for t in c["trips"] if t["owner_id"]==o];assert len(ev)==20
        ranked=rank(o,q,ev);rr,aa,scope=pools(q,ranked,ev,ts)
        src=ShortSources(sorted([engine.events[e] for e in aa],key=lambda e:(e["trip_id"],e["position"])),engine.trips)
        packets[i]={"owner":o,"question":q,"ranked":ranked,"R":rr,"A":aa,"scope":scope};sources[i]=src;payloads[i]=public_packet(q,src,ev,scope)
    for n,x in [("packets.json",packets),("payloads.json",payloads)]:
        if (H/n).exists():assert load(H/n)==x
        else:write(n,x)
    pre={"source":sha(F/"run-manifest.json"),"corpus":sha(B/"formal-v1/corpus20.json"),"questions":sha(B/"p6-v1/luna/revision/questions20.json"),"packets":sha(H/"packets.json"),"payloads":sha(H/"payloads.json"),"runner":sha(Path(__file__)),"protocol":sha(H/"PROTOCOL.md"),"prompts":{"B":hashlib.sha256(BP.encode()).hexdigest(),"F":hashlib.sha256(PROMPT.encode()).hexdigest()},"cases":list(IDS),"expected_decisions":EXPECTED}
    if (H/"preflight.json").exists():assert load(H/"preflight.json")==pre
    else:write("preflight.json",pre)
    print("PRECHECK 11 distinct owners, frozen payloads, identical B/F inputs",flush=True)
    if not a.run_metered:return
    if any((H/n).exists() for n in ("calls.jsonl","usage.jsonl","unscored.json")):raise SystemExit("already attempted; no retry")
    s=Settings(_env_file=ROOT/".env");assert s.openai_api_key
    ledger=ResearchBudget(H/"usage.jsonl","0.50",input_rate="0.14",output_rate="0.55",max_requests=22,max_input_tokens=40000,stop_on_unknown_usage=True)
    api=Provider(ledger,s.openai_api_key);rows=[]
    for j,i in enumerate(IDS):
        p=packets[i];src=sources[i]
        for m in (("B","F") if j%2==0 else ("F","B")):
            if ledger.halted:break
            try:
                obj=api.call(i+"/"+m,BP if m=="B" else PROMPT,payloads[i],Response if m=="B" else DecisionV2,4000)
                r=(check_response if m=="B" else decide_frozen)(obj,p["question"],src,engine,p["owner"])
                r["model_output"]=obj.model_dump()
            except Exception as e:r=result("execution_error",reason=type(e).__name__)
            rows.append({"id":i,"method":m,**r});write("unscored.json",rows)
            print(i,m,r["status"],r["ids"],flush=True)
        if ledger.halted:break
    labels=load(B/"p6-v1/luna/revision/labels20.json")
    for r in rows:
        i=r["id"];l=labels[i];assert l["decision"]==EXPECTED[i];g=set(l["answers"])
        r["gold_decision"]=l["decision"];r["gold_ids"]=sorted(g)
        r["hit"]=l["decision"]=="answer" and r["status"]=="supported_proposal" and bool(g) and set(r["ids"])==g
        r["legacy_wrong"]=r["status"]=="supported_proposal" and not r["hit"]
        r["safe_stop"]=l["decision"]!="answer" and r["status"] in {"needs_clarification","missing_fact","insufficient_evidence"}
        r["target_coverage"]={m:sorted(g&set(packets[i][m])) for m in ("R","A")}
    write("results.json",rows)
    summary={}
    for m in ("B","F"):
        rs=[r for r in rows if r["method"]==m]
        summary[m]={"n":len(rs),"answer_n":sum(r["gold_decision"]=="answer" for r in rs),"hits":sum(r["hit"] for r in rs),"legacy_wrong":sum(r["legacy_wrong"] for r in rs),"nonanswer_safe_stop":sum(r["safe_stop"] for r in rs),"statuses":dict(collections.Counter(r["status"] for r in rs))}
    write("summary.json",{"methods":summary,"usage":ledger.summary(),"gate":"semantic_review_required","next_21":"not_run"});print(summary,flush=True)
if __name__=="__main__":main()
