"""Offline audit of released TravelMemo artifacts (Python 3.10+, stdlib only)."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean

BASE = Path(__file__).resolve().parent
A = BASE / "artifacts"

def load(p):
    return json.loads(p.read_text(encoding="utf-8"))

def lines(p):
    with p.open(encoding="utf-8") as f:
        return [json.loads(s) for s in f if s.strip()]

def verify():
    m = load(BASE / "manifest.json")
    assert len(m["entries"]) == m["artifact_count"]
    seen = set()
    for e in m["entries"]:
        p = BASE / e["path"]
        assert p.resolve().is_relative_to(A.resolve()), e["path"]
        assert p not in seen, e["path"]
        seen.add(p)
        b = p.read_bytes()
        assert len(b) == e["bytes"] and sha256(b).hexdigest() == e["sha256"], e["path"]
    assert seen == {p for p in A.rglob("*") if p.is_file()}
    print("Verified artifact hashes:", len(seen))

def rank_metrics(ranks):
    return {"n": len(ranks), "MRR": round(mean(1/r if r else 0 for r in ranks), 6),
            "S@1": round(mean(r == 1 for r in ranks), 6),
            "S@5": round(mean(bool(r and r <= 5) for r in ranks), 6)}

def sts_metrics(rows):
    out = {}
    for m in sorted({r["method"] for r in rows}):
        a = [r for r in rows if r["method"] == m]
        status = Counter(r["STS"] for r in a)
        unsupported = Counter(r["unsupported"] for r in a)
        for r in a:
            t,e,d = (r[k] for k in ("T","E","D"))
            assert r["STS"] == (0 if 0 in (t,e,d) else 1 if (t,e,d)==(1,1,1) else 2)
        out[m] = {"n":len(a),"success":status[1],"fail":status[0],"unresolved":status[2],
                  "success_pct":round(100*status[1]/len(a),4),
                  "unsupported_yes":unsupported["yes"],
                  "unsupported_unknown":unsupported["uncertain"],
                  "factual_n":unsupported["yes"]+unsupported["no"]}
    return out

def main():
    verify()
    r = lines(A / "closeout/ranking/test-ranking.jsonl")
    u = [x for x in r if x["expected"] == "unique"]
    assert len(r)==3000 and len(u)==2400
    print("Synthetic ranking:", json.dumps({m:rank_metrics([x["methods"][m]["rank"] for x in u]) for m in ("bm25","e5","rrf","next")},indent=2))
    for d in ("evaluation-full","evaluation-adjacency-final"):
        a=load(A/d/"anonymous-ranks.json")
        print(d,json.dumps({m:rank_metrics([x["rank"] for x in a if x["method"]==m]) for m in sorted({x["method"] for x in a})},indent=2))
    n=A/"research-v2/next-stage/natural-recall"
    for d, expected in (("p0-full-semantic-v1",624),("b-plus-confirm-v1",414)):
        a=load(n/d/"scores.json"); assert len(a)==expected
        print(d,json.dumps(sts_metrics(a),indent=2))
    a=load(n/"b-plus-confirm-v1/scores.json")
    pairs={}
    for row in a:
        p=pairs.setdefault(row["key"],{})
        assert row["method"] not in p
        p[row["method"]]=row
    assert len(pairs)==207 and all(set(p)=={"B","BC"} for p in pairs.values())
    print("Paired outcomes:",dict(Counter((p["B"]["STS"]==1,p["BC"]["STS"]==1) for p in pairs.values())))
    print("Done: offline verification only; no model inference or deployment.")

if __name__=="__main__":
    main()
