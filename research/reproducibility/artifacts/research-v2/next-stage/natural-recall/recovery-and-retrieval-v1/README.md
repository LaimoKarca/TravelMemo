# TravelMemo 題庫救援與互動檢索

本目錄是本機探索性研究。沿用已保存的 Luna、Sol 和 P6 問句與手記。Luna B20／B60 是不同歷史範圍的快照。P6 救援組是事後修訂資料。

## 閱讀入口

- [結果與限制](REPORT.md)
- [原始程式快照和基線檢查點](baseline/checkpoint.json)
- [題庫救援檢查點](recovery/v2/checkpoint.json)
- [最終驗證檢查點](verification-checkpoint.json)
- [P6 逐題修復與證據](recovery/v2/independent.json)
- [Sol F20](recovery/v2/sol20.json) 和 [F60](recovery/v2/sol60.json) 逐題核對
- [Luna 原作者與修訂複核](../p6-v1/luna/revision/cases.json)
- [探索性評測程式](explore.py) 和 [方法檢查點](results/v5/method-checkpoint.json)

每組評測輸出有 `summary.json`、八方法與 Top-10 敏感度的 `outcomes.json`、`classifier.json`、`oracle-anchor.json` 和逐輪的 `interaction.json`。摘要依任務、線索、嚴格核心及決策分層。

| 資料 | 摘要 | 八方法紀錄 | 逐輪模擬 |
| --- | --- | --- | --- |
| Luna B20 | [摘要](results/v5/luna-B20/summary.json) | [排名](results/v5/luna-B20/outcomes.json) | [逐輪](results/v5/luna-B20/interaction.json) |
| Luna B60 | [摘要](results/v5/luna-B60/summary.json) | [排名](results/v5/luna-B60/outcomes.json) | [逐輪](results/v5/luna-B60/interaction.json) |
| P6 救援組 | [摘要](results/v5/independent/summary.json) | [排名](results/v5/independent/outcomes.json) | [逐輪](results/v5/independent/interaction.json) |
| Sol F20 | [摘要](results/v5/sol20/summary.json) | [排名](results/v5/sol20/outcomes.json) | [逐輪](results/v5/sol20/interaction.json) |
| Sol F60 | [摘要](results/v5/sol60/summary.json) | [排名](results/v5/sol60/outcomes.json) | [逐輪](results/v5/sol60/interaction.json) |

## 重現

在專案根目錄執行。E5 使用既有本機模型，評測啟動後會強制離線。每次重跑使用一個新結果目錄。

```powershell
$research = 'data/research-v2/next-stage/natural-recall/recovery-and-retrieval-v1'
& .\.venv\Scripts\python.exe -X utf8 -B "$research/recover.py"
& .\.venv\Scripts\python.exe -X utf8 -B "$research/explore.py" --run replay-01
& .\.venv\Scripts\python.exe -X utf8 -B -m pytest -p no:cacheprovider -q
```

單組執行附上 `--cohort independent` 等參數。現有標記按單題回收，原始與修復候選分欄。修復輸出是可重複驗證的固定資料。評測過程依序保存排名、分類、錨點診斷、逐輪及摘要。相同程式檢查點下可沿用已完成分組。`v1` 保存互動腳本因未處理任務中止而失敗前的排名，`v2` 到 `v4` 保存探索過程，`v5` 用於本輪報告。

互動腳本以同一題、同一提示政策執行各追問預算。目標 ID 僅在模擬使用者及評分端使用，檢索只接收問句和自然語句回饋。候選命中、系統提出和模擬確認是三個不同事件。模擬確認的分母是有單一目標的題目。「來源支持」指可驗證的引用與標記一致性，仍需人工才能全面判斷自由文字的事實。
