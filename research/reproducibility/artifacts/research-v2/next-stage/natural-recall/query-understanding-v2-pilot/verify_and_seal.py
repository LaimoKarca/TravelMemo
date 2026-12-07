from pathlib import Path
import json, hashlib, collections
base=Path(__file__).resolve().parent.parent
def read(p): return json.loads(p.read_text(encoding="utf-8"))
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
a=read(base/"query-understanding-v2-pilot"/"semantic-adjudication.json")
print("adjudication type",type(a).__name__,"length",len(a))
for name in ["query-understanding-v2-pilot","query-understanding-v2-pilot-r1"]:
    p=base/name
    rows=read(p/"results.json")
    assert len(rows)==210
    assert len({(r["band"],r["id"],r["method"]) for r in rows})==210
    counts=collections.Counter((r["band"],r["method"]) for r in rows)
    assert len(counts)==10 and set(counts.values())=={21}
    assert all(sum(r["score"]["has_target"] for r in rows if (r["band"],r["method"])==k)==11 for k in counts)
    errors=[(r["band"],r["id"],r["method"],r["result"].get("error")) for r in rows if r["result"]["status"]=="execution_error"]
    assert len(errors)==(2 if name.endswith("-r1") else 0)
    assert not any(r["score"]["target_set_hit"] for r in rows)
    files={f.name:sha(f) for f in sorted(p.iterdir()) if f.is_file() and f.name!="run-manifest.json"}
    source={str(f.relative_to(base)):sha(f) for n in ["query-understanding-v1","query-understanding-v1-experiment"] for f in sorted((base/n).glob("*manifest*.json"))}
    manifest={"sha256":files,"source_manifest_sha256":source,"rows":len(rows),"execution_errors":errors,"new_model_calls":0,"status":"exploratory_no_go"}
    (p/"run-manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    assert all(sha(p/k)==v for k,v in read(p/"run-manifest.json")["sha256"].items())
    print(name,len(files),"files verified;",len(rows),"rows;",len(errors),"errors")
