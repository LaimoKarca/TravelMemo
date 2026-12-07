from pathlib import Path
import json,hashlib
H=Path(__file__).resolve().parent;B=H.parent
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def load(p):return json.loads(p.read_text(encoding="utf-8"))
pre=load(H/"preflight.json")
for f,v in pre["source"].items():assert sha(B/f)==v,f
for f,v in pre["code"].items():assert sha(H/f)==v,f
for f,v in pre["artifacts"].items():assert sha(H/f)==v,f
for f,v in load(B/"p0-p2-compact-v1/run-manifest.json")["sha256"].items():assert sha(B/"p0-p2-compact-v1"/f)==v,f
s=load(H/"live-summary.json");cfg=load(H/"live-config.json")
assert cfg["runner"]==sha(H/"live.py") and cfg["preflight"]==sha(H/"preflight.json")
assert s["attempted"]==s["recorded"]==627 and s["complete_pairs"]==208
assert s["usage"]["requests"]==627 and s["usage"]["requests_without_verified_usage"]==0
assert len(load(H/"semantic-review-packets.json"))==624
assert all(s["paired"][m]["api_errors"]==s["paired"][m]["execution_errors"]==0 for m in ("B","F","C"))
assert len(load(H/"references.json"))==212
assert [(s["paired"][m]["answer_hits"],s["paired"][m]["nonanswer_safe_stop"]) for m in ("B","F","C")]==[(95,27),(89,37),(90,40)]
p=H/"REPORT.md";t=p.read_text(encoding="utf-8").replace("61|73|89","61|72|89").replace("完整625? 實際624筆","完整624筆")
p.write_text(t,encoding="utf-8")
(H/"LITERATURE.md").write_text((B/"p0-p2-compact-v1/LITERATURE.md").read_text(encoding="utf-8"),encoding="utf-8")
files={p.name:sha(p) for p in sorted(H.iterdir()) if p.is_file() and p.name!="run-manifest.json"}
(H/"run-manifest.json").write_text(json.dumps({"sha256":files,"status":"full_frozen_paired_structural_evaluation_semantic_review_partial","paired":208,"api_calls":627,"semantic_review_rows":45,"smoke":3,"budget_usd":s["usage"]["committed_usd"],"production_deployed":False},ensure_ascii=False,indent=2),encoding="utf-8")
assert all(sha(H/f)==v for f,v in files.items())
print("SEALED",len(files),"files; 208 pairs; 627 requests")
