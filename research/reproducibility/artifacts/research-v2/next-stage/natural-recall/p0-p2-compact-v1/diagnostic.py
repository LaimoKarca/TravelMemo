"""No API diagnostic on sealed ranking; not a C accuracy evaluation."""
from compact import *
from adaptive import pools, PROMPT as BP
from interface import PROMPT as FP,DecisionV2
from evaluate import load,sha,write
import json
def main():
    packets=load(B/"frozen-paired-11-v1/packets.json")
    corpus=load(B/"formal-v1/corpus20.json");es=corpus["events"];ts=corpus["trips"]
    out=[]
    for i,p in packets.items():
        ev=[e for e in es if e["owner_id"]==p["owner"]];tr=[t for t in ts if t["owner_id"]==p["owner"]]
        oldr,olda,oldscope=pools(p["question"],p["ranked"],ev,tr)
        assert olda==p["A"]
        newr,newa,scope=shared_pools(p["question"],p["ranked"],ev,tr)
        assert oldr==newr
        out.append({"id":i,"old":olda,"shared_normalized":newa,"added":sorted(set(newa)-set(olda)),"removed":sorted(set(olda)-set(newa)),"dates":scope["dates"],"coverage":[{"date":dt["value"],"total":sum(date_matches(e["date"],dt["value"]) for e in ev),"old":sum(e["id"] in olda and date_matches(e["date"],dt["value"]) for e in ev),"new":sum(e["id"] in newa and date_matches(e["date"],dt["value"]) for e in ev)} for dt in scope["dates"]]})
    schemas={m:obj.model_json_schema() for m,obj in [("B",Response),("F",DecisionV2),("C",Compact)]}
    size={m:{"prompt_chars":len(prompt),"schema_chars":len(json.dumps(schemas[m],ensure_ascii=False,separators=(",",":")))} for m,prompt in [("B",BP),("F",FP),("C",PROMPT)]}
    write("compact-schema.json",schemas["C"])
    (H/"compact-prompt.txt").write_text(PROMPT,encoding="utf-8")
    write("diagnostic.json",{"date_scope":out,"interface_size":size,"new_api_calls":0,"C_live_tested":False})
    print(json.dumps({"changed":[x for x in out if x["added"] or x["removed"]],"interface_size":size},ensure_ascii=False))
if __name__=="__main__":main()
