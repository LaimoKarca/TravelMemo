"""R1: food/drink action-object scoped NLI; only a diagnostic post-hoc repair."""
import re, json, collections, time
import nli_pilot as v1
from paired import H,OLD,load,write
import evidence_executor as ev
BASE_PAIRS=v1.pairs
BASE_EVIDENCE=v1.NLI.evidence
BASE_NEG=v1.negcases
def action_pairs(a,e):
    if a.get("field") not in {"drink","dish"}:return BASE_PAIRS(a,e)
    if not isinstance(a["value"],str) or a.get("op") not in {"semantic","eq"}:return []
    if not ev.safe(e["notes"]):return []
    out=[]
    verbs="點喝買" if a["field"]=="drink" else "點吃買"
    # Match only an explicitly recorded action followed by its object, not location/venue.
    for c in ev.clauses(e["notes"]):
        for m in re.finditer(r"(["+verbs+r"])(?:了|過)?([^，。；！？]{1,35})",c):
            obj=m[2].strip()
            if re.search("菜單|招牌|價目|看見|看到|想|店|攤|館|帶給|給朋友|給家人",obj):continue
            verb=m[1];out.append(("我"+verb+obj+"。","我"+verb+a["value"]+"。"))
    return out
def evidence(self,a,e):
    ps=action_pairs(a,e)
    if not ps:return ev.proof(ev.UNK,provider="nli_action_guarded",reason="not eligible")
    self.predict(ps)
    p,s=max(((p,self.cache[p]) for p in ps),key=lambda z:z[1]["entailment"])
    ok=s["entailment"]>=v1.THRESHOLD and s["entailment"]-max(s["neutral"],s["contradiction"])>=v1.MARGIN
    return {**ev.proof(ev.SUP if ok else ev.UNK,e["notes"] if ok else "",provider="nli_action_guarded",reason="uncalibrated entailment over scoped action or source; not fact proof"),"premise":p[0],"hypothesis":p[1],"scores":s}
def negative():
    def a(f,v):return {"atom":"a","kind":"condition","field":f,"op":"semantic","value":v}
    return BASE_NEG()+[
    (a("drink","咖啡"),"我走進咖啡館，點了抹茶拿鐵。"),(a("drink","紅茶"),"我到紅茶店點了冬瓜茶。"),
    (a("dish","牛肉麵"),"我在牛肉麵店吃了水餃。"),(a("dish","牛肉麵"),"我看了牛肉麵的菜單，點了一碗乾麵。"),
    (a("drink","紅茶"),"我替同事買了紅茶。"),(a("drink","咖啡"),"我點了紅茶，朋友喝了咖啡。"),
    (a("drink","紅茶"),"我在茶館看到紅茶，最後只買水。"),(a("drink","咖啡"),"我點了紅茶和蛋糕。")]
def main():
    v1.pairs=action_pairs;v1.NLI.evidence=evidence;v1.negcases=negative
    orig=v1.write
    v1.write=lambda n,v:orig("nli-r1-pilot.json" if n=="nli-pilot.json" else n,v)
    v1.main()
if __name__=="__main__":main()
