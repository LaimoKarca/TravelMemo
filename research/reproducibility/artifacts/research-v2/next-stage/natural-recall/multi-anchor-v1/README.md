# 多錨點探索回歸

[研究報告](REPORT.md) 說明方法選擇、追問負擔與失敗案例。

| 產物 | 用途 |
| --- | --- |
| [replay.py](replay.py) | 用既有本機 E5、題目、標記及同一套模擬規則重播單錨點與各 K 值。 |
| [summarize.py](summarize.py) | 核對逐題配對、預算、純排名和目前程式檢查點，彙總回答、追問、召回與成本。 |
| [配對摘要](paired/summary.json) | 五組比較、各輪分母及各子群資料。 |
| [Luna B20 單錨點](paired/single/luna-B20.json)、[Luna B20 K=5](paired/k5/luna-B20.json) | 逐題輸入、錨點、合法路徑、候選、否定、回答與失敗歸因。其他 K 與題組在同一輸出目錄。 |
| [Neo4j 檢查程式](verify_neo4j.py)、[實測結果](neo4j-verification.json) | 在本機回環的空資料庫驗證路徑、版本、權限，並計算固定案例的查詢數與時間。 |
| [上一輪](../recall-loss-v1/README.md) | 舊回放、封存模型與方法來源。 |

## 重現

由專案根目錄執行。使用已存在的本機 E5 權重，兩組回放都先逐題重算 BM25、E5、RRF 並核對封存排名。輸出請指定新目錄。

```powershell
$study = 'data/research-v2/next-stage/natural-recall/multi-anchor-v1'
& .\.venv\Scripts\python.exe -X utf8 -B "$study/replay.py" single --run paired-repeat
& .\.venv\Scripts\python.exe -X utf8 -B "$study/replay.py" variants --run paired-repeat
& .\.venv\Scripts\python.exe -X utf8 -B "$study/summarize.py" --run paired-repeat
```

程式接受 `--cohort luna-B20` 等參數做單組回放，獨立執行 `k1`、`k3`、`k5` 或 `k10` 也可。完整摘要需要五組及全部模式。

Neo4j 檢查只接受回環埠，而且會先確認資料庫為空。以本機已有的 Neo4j 映像啟動一個臨時容器，僅將 Bolt 綁定 `127.0.0.1` 的暫用埠，無主機資料掛載。容器就緒後執行 `python verify_neo4j.py <埠號>`，完成後停止並移除該容器。
