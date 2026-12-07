from pathlib import Path
import hashlib,json
H=Path(__file__).resolve().parent
B=H.parent
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def load(p):return json.loads(p.read_text(encoding="utf-8-sig"))
pre=load(H/"preflight.json")
assert pre["source"]==sha(B/"answer-decision-frozen-v1/run-manifest.json")
assert pre["corpus"]==sha(B/"formal-v1/corpus20.json")
assert pre["questions"]==sha(B/"p6-v1/luna/revision/questions20.json")
for key,name in [("packets","packets.json"),("payloads","payloads.json"),("runner","run.py"),("protocol","PROTOCOL.md")]:
    assert pre[key]==sha(H/name),key
for n in ("answer-decision-frozen-v1","answer-decision-v2-live","answer-decision-v2","adaptive-retrieval-v1","simplified-hybrid-v1","llm-centric-contract-v2","llm-centric-pilot-v1"):
    p=B/n
    assert all(sha(p/f)==v for f,v in load(p/"run-manifest.json")["sha256"].items()),n
r=load(H/"results.json");c=[json.loads(z) for z in (H/"calls.jsonl").read_text(encoding="utf-8").splitlines()]
s=load(H/"summary.json");payloads=load(H/"payloads.json");packets=load(H/"packets.json")
assert len(r)==len(c)==22 and len(packets)==11 and len({p["owner"] for p in packets.values()})==11
assert len({(x["id"],x["method"]) for x in r})==22
for z in c:
    i,m=z["label"].split("/")
    assert z["status"]=="success" and z["input"]==payloads[i]
    assert hashlib.sha256(z["instructions"].encode()).hexdigest()==pre["prompts"][m]
    assert z["output"]==next(x["model_output"] for x in r if (x["id"],x["method"])==(i,m))
assert [(s["methods"][m]["hits"],s["methods"][m]["legacy_wrong"],s["methods"][m]["nonanswer_safe_stop"]) for m in ("B","F")]==[(5,4,2),(4,1,4)]
assert s["usage"]["requests"]==22 and s["usage"]["requests_without_verified_usage"]==0
assert s["next_21"]=="not_run"
(H/"LITERATURE.md").write_text((B/"answer-decision-frozen-v1/LITERATURE.md").read_text(encoding="utf-8"),encoding="utf-8")
files={p.name:sha(p) for p in H.iterdir() if p.is_file() and p.name!="run-manifest.json"}
(H/"run-manifest.json").write_text(json.dumps({"sha256":files,"source":pre["source"],"scoring_labels_sha256":sha(B/"p6-v1/luna/revision/labels20.json"),"status":"no_go_expand_diagnostic","api_calls":22,"next_21":"not_run"},ensure_ascii=False,indent=2),encoding="utf-8")
assert all(sha(H/f)==v for f,v in files.items())
print("SEALED",len(files),"files; 22 model calls; 11 paired cases; no-go expansion")
