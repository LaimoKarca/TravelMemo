from pathlib import Path
import hashlib,json,subprocess,sys
H=Path(__file__).resolve().parent; B=H.parent
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
load=lambda p:json.loads(p.read_text(encoding="utf-8"))
names=["query-understanding-v1-experiment","query-understanding-v2-pilot","query-understanding-v2-pilot-r1","query-understanding-evidence-v1","query-understanding-paired-v1"]
for n in names:
    p=B/n
    assert all(sha(p/f)==h for f,h in load(p/"run-manifest.json")["sha256"].items()),n
r=load(H/"results.json");s=load(H/"summary.json")
assert len(r)==5 and s["hits"]==1 and s["wrong"]==s["errors"]==0 and s["gate"]=="fail"
assert load(H/"initial-summary.json")["errors"]==1
test=subprocess.run([sys.executable,"-X","utf8","-B",str(H/"test_cpu.py")],capture_output=True,text=True,encoding="utf-8")
(H/"tests.log").write_text(test.stdout+test.stderr,encoding="utf-8");assert test.returncode==0
prior=(B/"query-understanding-paired-v1/LITERATURE.md").read_text(encoding="utf-8")
(H/"LITERATURE.md").write_text("# 本輪文獻延續\n\n未新增文獻；延續前輪書目與設計決策。TOP/QDMR支援角色與依賴，FEVER/FActScore/ALCE/Sufficient Context支援逐條證據及未知處理，BM25/E5/RRF維持原檢索；不宣稱重製。NLI僅研究對照，本輪未載入。硬體限制見 ../hardware-constrained-design-v1/DECISION.md。\n\n---\n\n"+prior,encoding="utf-8")
files={f.name:sha(f) for f in sorted(H.iterdir()) if f.is_file() and f.name!="run-manifest.json"}
(H/"run-manifest.json").write_text(json.dumps({"sha256":files,"sources":{n:sha(B/n/"run-manifest.json") for n in names},"status":"D1_no_go","new_api_calls":0},ensure_ascii=False,indent=2),encoding="utf-8")
assert all(sha(H/f)==h for f,h in files.items())
print("PASS",len(files),"files sealed, 17 tests, D1 fail, D2/D3 not run")
