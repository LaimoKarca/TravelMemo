# 結構化回憶檢索

[研究報告](REPORT.md) 整理同題比較、錨點流失、模型試點及產品建議。

| 檔案 | 用途 |
| --- | --- |
| [最終重播摘要](evidence-checked/summary.json) | 五個題組、原始單錨點與舊 K=5、A／B、K 值、真實 Luna 配對子集 |
| [B20 B＋A 逐題結果](evidence-checked/b-a/luna-B20.json) | 每輪解析、錨點、路徑、候選、回答與主要失敗原因 |
| [B20 完整 Luna 逐題結果](evidence-checked/luna-full/luna-B20.json) | 快照觸發、詞類使用、排序和回答 |
| [封存檢查點](evidence-checked/checkpoint.json) | 基線、快照、程式與回放的來源核對 |
| [試點清單](luna-pilot/manifest.json)、[真實回覆快照](luna-pilot/snapshots.jsonl)、[計量摘要](luna-pilot/usage-summary.json) | 試點輸入、模型輸出及請求成本 |
| [Neo4j 實測](neo4j-verification.json) | 合法 NEXT、跨帳號、過期版本、瑕疵邊及查詢延遲 |

## 重現

從專案根目錄執行，使用已安裝的本機 E5 權重。輸出指定新目錄。重播讀取試點快照，全程不呼叫模型 API。

```powershell
$study = 'data/research-v2/next-stage/natural-recall/structured-recall-v1'
$env:HF_HUB_OFFLINE = '1'
$env:TRANSFORMERS_OFFLINE = '1'
.\.venv\Scripts\python.exe -X utf8 -B "$study/replay.py" --run reproduction
.\.venv\Scripts\python.exe -X utf8 -B "$study/summarize.py" --run reproduction
```

只需驗證單一配置時，以 `--cohort luna-B20 --mode b-a` 重播。產生完整摘要需要所有配置。程式會核對封存的單錨點與舊 K=5，並以同一個互動模擬器重播後續配置。`paired`、`verified` 和 `release` 保留中間檢查點，最終比較用 `evidence-checked`。

[試點程式](pilot.py) 預設只列預選題目。這批模型輸出和計量紀錄已保存，重現時直接使用快照。呼叫上限及費率預留由程式與計量器共同檢查。

[Neo4j 驗證程式](verify_neo4j.py) 僅接受回環的暫用 Bolt 埠，並先檢查資料庫為空。使用本機 Neo4j 映像啟動無主機資料目錄掛載的臨時容器，執行 `python verify_neo4j.py <埠號>`。測完停止並移除容器。驗證結果採新增寫入，重跑前保留原產物。
