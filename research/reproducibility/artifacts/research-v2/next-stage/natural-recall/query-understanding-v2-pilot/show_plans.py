# Compact question-only display for semantic adjudication. No corpus/answers/rank access.
from pathlib import Path
import json,sys
H=Path(__file__).resolve().parent
rows=json.loads((H/"normalized-plans.json").read_text(encoding="utf-8"))
qs=[json.loads(s) for s in (H.parent/"query-understanding-v1/questions.jsonl").read_text(encoding="utf-8").splitlines()]
def fmt(r):
    d={"i":r["intent"],"u":r["answer_unit"],"p":r["projection"],"rel":r["relation"]["operator"],"scope":r["relation"]["scope"],"q":r["quantifier"]}
    for k in ("anchor","target","end_anchor","related_event","background","ordinal","ordinal_basis","anchor_ref","target_ref","scope_ref","relation_subject","visit_count","exclude_same_event","exclude_same_place"):
        if r.get(k) is not None and r[k]!=[]:d[k]=r[k]
    if r["conditions"]:
        d["c"]=[(x["role"],x["field"],x["op"],x["value"],x.get("binding") or "",x["certainty"]) for x in r["conditions"]]
    return d
start=int(sys.argv[1]);end=int(sys.argv[2])
for q in qs[start:end]:
    print(q["id"],q["question"])
    for m in ("Q0","Q1","Q2","Q3","Q4"):
        p=next(x["plans"] for x in rows if x["id"]==q["id"] and x["method"]==m)
        print(m,json.dumps([[fmt(r) for r in v["requests"]] for v in p],ensure_ascii=False,separators=(",",":")))
