from judge import *
def main():
    scores=load(H/"scores.json");ref=load(H/"reference-review.json");supported={x["key"] for x in ref if x["status"]=="supported"}
    old=load(S/"live-summary.json");ret=load(S/"retrieval.json")
    refstatus={x["key"]:x["status"] for x in ref}
    def stats(a):
        return {"n":len(a),"T":sum(r["T"]==1 for r in a),"E":sum(r["E"]==1 for r in a),"D":sum(r["D"]==1 for r in a),"STS":sum(r["STS"]==1 for r in a),"STS_unknown":sum(r["STS"]==2 for r in a),"unsupported_yes":sum(r["unsupported"]=="yes" for r in a),"unsupported_no":sum(r["unsupported"]=="no" for r in a),"unsupported_unknown":sum(r["unsupported"]=="uncertain" for r in a)}
    s={}
    for m in ("B","F","C"):
        a=[x for x in scores if x["method"]==m]
        direct=[x for x in a if x["gold_decision"]=="answer"]
        s[m]={"supported_reference_only":stats([x for x in a if x["key"] in supported]),"questioned_reference_only":stats([x for x in a if x["key"] not in supported]),"direct_value_not_event_hit":sum(x["T"]==1 and not x["strict_hit"] for x in direct),"direct_event_hit_not_STS":sum(x["strict_hit"] and x["STS"]!=1 for x in direct),"clarification_by_gold":{d:{"n":sum(x["gold_decision"]==d and x["status"]=="needs_clarification" for x in a),"D_pass":sum(x["gold_decision"]==d and x["status"]=="needs_clarification" and x["D"]==1 for x in a),"D_fail":sum(x["gold_decision"]==d and x["status"]=="needs_clarification" and x["D"]==0 for x in a)} for d in sorted({x["gold_decision"] for x in a})}}
    write("sensitivity.json",s)
    print(json.dumps(s,ensure_ascii=False))
if __name__=="__main__":main()
