"""Post-hoc descriptive comparison; do not mix structural and semantic results."""
from pathlib import Path
import json,collections,statistics,random,hashlib
H=Path(__file__).resolve().parent;B=H.parent
def load(p):return json.loads(p.read_text(encoding="utf-8"))
def write(n,x):(H/n).write_text(json.dumps(x,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
def main():
    refs=load(H/"references.json");rows=load(H/"live-results.json");ret=load(H/"retrieval.json");s=load(H/"live-summary.json")
    methods=("B","F","C");groups=collections.defaultdict(dict)
    for r in rows:groups[r["key"]][r["method"]]=r
    keys=[k for k,v in groups.items() if set(v)==set(methods)]
    ans=[k for k in keys if refs[k]["decision"]=="answer"]
    non=[k for k in keys if refs[k]["decision"]!="answer"]
    diag={"complete_pairs":len(keys),"answer_n":len(ans),"nonanswer_n":len(non),"by_method":{},"paired_retrieval":{}}
    for m in methods:
        a=[groups[k][m] for k in keys];aa=[groups[k][m] for k in ans];nn=[groups[k][m] for k in non]
        diag["by_method"][m]={"answer_failure_with_all_targets_in_packet":sum(r["target_available"] and not r["strict_hit"] for r in aa),"answer_failure_without_all_targets_in_packet":sum(not r["target_available"] and not r["strict_hit"] for r in aa),"answer_status":dict(collections.Counter(r["status"] for r in aa)),"nonanswer_status_by_gold":{d:dict(collections.Counter(r["status"] for r in nn if r["gold_decision"]==d)) for d in sorted({r["gold_decision"] for r in nn})},"nonanswer_reason_counts":dict(collections.Counter(r["reason"] or "model decision/no reason" for r in nn if r["status"]!="supported_proposal")),"all_answer_rejection_reasons":dict(collections.Counter(r["reason"] or "model decision/no reason" for r in aa if r["status"]!="supported_proposal"))}
    # Match same question IDs only across both history snapshots; not independent samples.
    ids=sorted({k.split("/",1)[1] for k in keys if k.startswith("luna-B20/")} & {k.split("/",1)[1] for k in keys if k.startswith("luna-B60/")})
    same=[i for i in ids if refs["luna-B20/"+i]["decision"]==refs["luna-B60/"+i]["decision"]=="answer"]
    diag["density_paired_answer_ids"]=len(same)
    diag["density_strict_hits"]={m:{band:sum(groups["luna-B"+band+"/"+i][m]["strict_hit"] for i in same) for band in ("20","60")} for m in methods}
    # Retrospective sensitivity: reverse traversal along existing NEXT is valid.
    ref=refs["independent/N028"];corpus=load(B/"p6-v1/independent/corpus.json");edges={(e["from_id"],e["to_id"]) for e in corpus["edges"]}
    rr=next(x for x in ret if x["key"]=="independent/N028");pack=load(H/"packets.json")["independent/N028"]
    rev=all(all((y,x) in edges for x,y in zip(p,p[1:])) for p in ref["paths"])
    diag["N028_reverse_audit_sensitivity"]={"reverse_valid":rev,"excluded_from_frozen_primary":True,"target_all_in_packet":set(ref["answers"])<=set(pack["normalized"]),"normalized_path_in_packet_reverse":sum(set(p)<=set(pack["normalized"]) and all((y,x) in edges for x,y in zip(p,p[1:])) for p in ref["paths"]),"path_n":len(ref["paths"])}
    write("analysis.json",diag);print(json.dumps(diag,ensure_ascii=False))
if __name__=="__main__":main()
