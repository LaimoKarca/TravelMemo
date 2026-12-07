import json
from pathlib import Path
H=Path(__file__).resolve().parent
rows=json.loads((H/"guarded-nli-results.json").read_text(encoding="utf-8"))
packets=json.loads((H/"packets.json").read_text(encoding="utf-8"))
lookup={(r["band"],r["case"],r["method"],r["mode"]):r for r in packets}
for x in rows:
    if x["band"]!=20 or x["case"] not in {"Q013","Q054","Q059","Q070"} or not (x["method"]=="Q0" or x["method"] in {"Q2","Q3","Q4"} and x["mode"]=="normalized" and x["hit"]):continue
    ps=lookup[(x["band"],x["case"],x["method"],x["mode"])]["packets"]
    print("\n",x["case"],x["method"],x["mode"],x["status"],x["ids"])
    for p,r in zip(ps,x["readings"]):
        if not p:continue
        c=p["compiled"]
        print(p["question"],c["op"],c["scope"],c["quantifier"],c["projection"],[(a["atom"],a["role"],a.get("field","cue"),a["value"]) for a in c["atoms"]])
        t=r.get("trace",{})
        for y in t.get("first",[]):
            print(" first",y["event"],y["state"],"partial",y["partial"],[(a["atom"]["atom"],a["state"],a.get("provider"),round(a.get("scores",{}).get("entailment",0),2)) for a in y["items"]])
        for b in t.get("branches",[]):
            print(" branch",b["anchor"],"trunc",b["truncated"])
            for y in b["rows"]:
                if y["state"]!="contradicted":print(" target",y["event"],y["state"],"partial",y["partial"],[(a["atom"]["atom"],a["state"],a.get("provider"),round(a.get("scores",{}).get("entailment",0),2)) for a in y["items"]])
