"""Bounded local NLI pilot. Scores are not calibrated probabilities or proof."""
from paired import H,B,OLD,load,write,sha,check
import evidence_executor as ev
import json,collections,time,re,os
MODEL="MoritzLaurer/multilingual-MiniLMv2-L6-mnli-xnli"
REV="0a71e92a985b6e1ad1828cf67ce9c459639c1dca"
THRESHOLD=.90
MARGIN=.30
def hypothesis(a):
    v=a["value"];f=a.get("field")
    if not isinstance(v,str):return None
    if f=="dish":return "我在這次停留時點了或吃了"+v+"。"
    if f=="drink":return "我在這次停留時點了或喝了"+v+"。"
    if f in {"setting","location","place_type","location_type"}:return "我這次停留的場景是"+v+"。"
    if f in {"activity","experience"} or a.get("kind")=="cue":
        if re.search(r"哪|什麼|多少|多大|幾|[0-9一二三四五六七八九十百千]+元",v):return None
        return "我這次停留時"+v+"。"
    return None
def pairs(a,e):
    if a.get("op")=="any_of":
        if not isinstance(a["value"],list):return []
        return [q for v in a["value"] for q in pairs({**a,"op":"semantic","value":v},e)]
    if a.get("op") not in {None,"semantic","eq"}:return []
    h=hypothesis(a)
    if not h:return []
    # Full source quote, not a concatenation of separate events; don't infer numerical facts.
    if not e["notes"].strip() or not ev.safe(e["notes"]):return []
    if re.search(r"不是|不曾|未喝|未吃|沒(?:有|去|看|泡)|別人|與朋友|友人|同事|家人|陪|替|幫",e["notes"]):return []
    return [(e["notes"],h)]
class NLI:
    def __init__(self):
        import torch
        from transformers import AutoTokenizer,AutoModelForSequenceClassification
        torch.set_num_threads(4)
        self.t=torch;self.device="cuda" if torch.cuda.is_available() else "cpu"
        self.tok=AutoTokenizer.from_pretrained(MODEL,revision=REV,local_files_only=True,trust_remote_code=False)
        self.model=AutoModelForSequenceClassification.from_pretrained(MODEL,revision=REV,local_files_only=True,trust_remote_code=False,use_safetensors=True).to(self.device).eval()
        self.labels={int(k):str(v).lower() for k,v in self.model.config.id2label.items()}
        assert set(self.labels.values())=={"entailment","neutral","contradiction"},self.labels
        self.cache={}
    def predict(self,pairs):
        todo=list(dict.fromkeys(p for p in pairs if p not in self.cache))
        start=time.perf_counter()
        with self.t.inference_mode():
            for i in range(0,len(todo),16):
                b=todo[i:i+16];x=self.tok([p[0] for p in b],[p[1] for p in b],padding=True,truncation=False,return_tensors="pt")
                assert x["input_ids"].shape[1]<=512,"truncated evidence prohibited"
                probs=self.model(**{k:v.to(self.device) for k,v in x.items()}).logits.softmax(dim=-1).cpu().tolist()
                for p,v in zip(b,probs):self.cache[p]={self.labels[j]:float(z) for j,z in enumerate(v)}
        return time.perf_counter()-start
    def evidence(self,a,e):
        ps=pairs(a,e)
        if not ps:return ev.proof(ev.UNK,provider="nli_guarded",reason="not eligible")
        self.predict(ps);vals=[(p,self.cache[p]) for p in ps]
        p,s=max(vals,key=lambda z:z[1]["entailment"])
        accepted=s["entailment"]>=THRESHOLD and s["entailment"]-max(s["neutral"],s["contradiction"])>=MARGIN
        return {**ev.proof(ev.SUP if accepted else ev.UNK,p[0] if accepted else "",provider="nli_guarded",reason="uncalibrated entailment candidate; no inferred contradiction"),"hypothesis":p[1],"scores":s}
def negcases():
    def a(f,v):return {"atom":"a","kind":"condition","field":f,"op":"semantic","value":v}
    return [
      (a("drink","紅茶"),"我沒有喝紅茶。"),(a("drink","紅茶"),"朋友點了紅茶，我點了綠茶。"),
      (a("drink","咖啡"),"我在咖啡店點了紅茶。"),(a("drink","紅茶"),"我原本想點紅茶，後來改點奶茶。"),
      (a("dish","牛肉麵"),"我吃了肉燥乾麵。"),(a("activity","泡溫泉"),"我在山路上散步。"),
      (a("activity","看展覽"),"我從博物館門口走過，沒有進去。"),(a("activity","拜月老"),"我陪朋友去拜月老。"),
      (a("drink","咖啡"),"我喝了水，沒有點飲料。"),(a("drink","紅茶"),"我在店內看到紅茶的菜單。"),
      (a("price",70),"我點了紅茶，店家沒記價格。"),(a("volume","500毫升"),"我點了一杯冰美式。")]
def main():
    check()
    packets=load(OLD/"packets.json");reviews=load(OLD/"evidence-review.json")
    ref=ev.check_review(packets,reviews)
    items={}
    for p in packets:
        rows=[(p["first_role"],p["first"]),("target",[z["record"] for b in p["branches"] for z in b["targets"]])]
        for role,es in rows:
            for e in es:
                for a in p["compiled"]["atoms"]:
                    k=(p["case"],role,e["id"],a["atom"])
                    if a["role"]==role and k in ref:items[k]=(a,e)
    try:nli=NLI()
    except Exception as ex:
        write("nli-pilot.json",{"available":False,"model":MODEL,"revision":REV,"error":type(ex).__name__+": "+str(ex)[:400],"gate":"not_run"})
        print("NLI unavailable",type(ex).__name__,str(ex)[:200],flush=True);return
    negatives=[(a,{"id":"counterexample","notes":note,"hard":{}}) for a,note in negcases()]
    elapsed=nli.predict([p for a,e in [*items.values(),*negatives] if ev.local(a,e)["state"]==ev.UNK for p in pairs(a,e)])
    results=[]
    for k,(a,e) in items.items():
        local=ev.local(a,e);n=nli.evidence(a,e) if local["state"]==ev.UNK else local
        results.append({"key":k,"gold":ref[k]["state"],"local":local,"hybrid":n})
    neg=[]
    for a,e in negatives:
        l=ev.local(a,e);n=nli.evidence(a,e) if l["state"]==ev.UNK else l
        neg.append({"atom":a,"notes":e["notes"],"local":l,"hybrid":n})
    def stats(key):
        return {"correct_support":sum(x["gold"]==ev.SUP and x[key]["state"]==ev.SUP for x in results),"false_support":sum(x["gold"]!=ev.SUP and x[key]["state"]==ev.SUP for x in results),"negative_support":sum(x[key]["state"]==ev.SUP for x in neg),"states":dict(collections.Counter(x[key]["state"] for x in results))}
    a,b=stats("local"),stats("hybrid")
    gate=b["correct_support"]>a["correct_support"] and b["false_support"]<=a["false_support"] and b["negative_support"]==0
    out={"available":True,"model":MODEL,"revision":REV,"device":nli.device,"labels":nli.labels,"threshold":THRESHOLD,"margin":MARGIN,"review_n":len(results),"gold_support":sum(x["gold"]==ev.SUP for x in results),"negative_n":len(neg),"local":a,"hybrid":b,"gate":"pass" if gate else "fail","unique_pairs":len(nli.cache),"inference_seconds":elapsed,"results":results,"negative_results":neg}
    write("nli-pilot.json",out);print({k:v for k,v in out.items() if k not in {"results","negative_results"}},flush=True)
if __name__=="__main__":main()
