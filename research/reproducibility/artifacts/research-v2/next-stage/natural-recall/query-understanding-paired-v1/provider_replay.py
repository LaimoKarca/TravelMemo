"""Full automatic provider comparison on sealed packets, no gold during execution."""
from paired import H,B,OLD,load,write,sha,check,score
import nli_pilot as v1,nli_r2 as r2
import evidence_executor as ev
import time,collections,json
def main():
    check();assert sha(H/"packets.json")==load(H/"packet-seal.json")["sha256"]
    assert load(H/"nli-r2-pilot.json")["gate"]=="pass"
    packets=load(H/"packets.json"); baseline=load(H/"local-results.json")
    assert len(packets)==len(baseline)==378
    r2.install();base=ev.local
    model=v1.NLI()
    pairs=[]
    for row in packets:
        for p in row["packets"]:
            if not p:continue
            for role,es in [(p["first_role"],p["first"]),("target",[z["record"] for b in p["branches"] for z in b["targets"]])]:
                for e in es:
                    for a in p["compiled"]["atoms"]:
                        if a["role"] in {role,"scope"} and base(a,e)["state"]==ev.UNK:pairs.extend(v1.pairs(a,e))
    elapsed=model.predict(pairs);print("NLI unique precomputed",len(model.cache),"seconds",elapsed,flush=True)
    def hybrid(a,e):
        x=base(a,e)
        return model.evidence(a,e) if x["state"]==ev.UNK else x
    results={}
    for provider,fn in (("guarded-local",base),("guarded-nli",hybrid)):
        ev.local=fn;out=[]
        for row,orig in zip(packets,baseline):
            key={k:row[k] for k in ("band","case","method","mode")}
            assert all(orig[k]==v for k,v in key.items())
            t=time.perf_counter();readings=[]
            for p,r in zip(row["packets"],orig["readings"]):
                readings.append(ev.execute(p,{},"local_only") if p else r)
            sig=[(r["status"],sorted(r["ids"]),r.get("facts",{})) for r in readings]
            final=readings[0] if readings and all(s==sig[0] for s in sig) else {"status":"needs_clarification" if readings else "unsupported","ids":[]}
            out.append({**key,"status":final["status"],"ids":final["ids"],"readings":readings,"elapsed_ms":(time.perf_counter()-t)*1000})
        write(provider+"-unscored.json",out);score(out,provider)
        results[provider]=out
    ev.local=base
    write("nli-runtime.json",{"unique_pairs":len(model.cache),"precompute_seconds":elapsed,"device":model.device,"model":v1.MODEL,"revision":v1.REV,"note":"local CPU batch precompute; per-row elapsed excludes retrieval and NLI precompute; not production latency","model_api_calls":0})
    # Differences across providers and parser normalization; no pooling as independent cases.
    a,b=results.values();diff=[]
    for x,y in zip(a,b):
        if (x["status"],x["ids"])!=(y["status"],y["ids"]):
            diff.append({k:x[k] for k in ("band","case","method","mode")}|{"local":x["status"],"nli":y["status"],"local_ids":x["ids"],"nli_ids":y["ids"],"local_hit":x["hit"],"nli_hit":y["hit"],"local_wrong":x["wrong"],"nli_wrong":y["wrong"]})
    write("provider-differences.json",diff)
    print("changed",len(diff),"new hits",sum(x["nli_hit"] and not x["local_hit"] for x in diff),"lost hits",sum(x["local_hit"] and not x["nli_hit"] for x in diff),"new wrong",sum(x["nli_wrong"] and not x["local_wrong"] for x in diff),flush=True)
if __name__=="__main__":main()
