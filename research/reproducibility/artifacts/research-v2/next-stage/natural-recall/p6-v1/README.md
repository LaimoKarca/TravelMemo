# TravelMemo P6 私人研究資料

P6 沿用 40 本 Luna 虛構手記修訂題庫，以兩種歷史範圍分別做探索性分析。方法及規則封存後，才建立新旅人的小型獨立組。全部成果留在私有研究目錄。

## 檔案入口

- [研究摘要與執行狀態](REPORT.md)
- [五題結構核對與原始證據](luna/pilot-structural.json)
- [Luna 探索性判讀與具體失敗案例](luna/interpretation.md)
- [10 題獨立作者抽查題本](independent/AUTHOR-REVIEW.md)
- [獨立題庫逐題品質](independent/quality.json) 與 [單次排名摘要](results/independent/summary.json)
- [既有 P5 稽核](../formal-v1/p5-audit/v1/README.md)
- [既有 P5.1 題目草案](../p51-repair-v1/README.md)
- [執行入口](run.py) 與 [隔離驗收](test_p6.py)

## 可重現流程

在專案根目錄使用既有 Python 虛擬環境與本機 E5。

```powershell
$p6 = 'data/research-v2/next-stage/natural-recall/p6-v1'
& .\.venv\Scripts\python.exe -B -m unittest discover -s $p6 -p test_p6.py
& .\.venv\Scripts\python.exe -B "$p6/run.py" status
```

有研究執行授權時，以 `run.py all` 依序完成修訂、Luna 探索、方法封存、獨立資料生成和單次排名。原始資料輸入及模型方法均採私有封存。每次 Sol 呼叫先登記，總上限 25 次。已驗證的階段檔會重用。需要先執行單獨階段時，可用 `pilot-structural`、`pilot`、`revision`、`luna`、`freeze`、`independent` 或 `rank-independent`。單獨的 `revision` 只整理既有複核資料。既有排名與封存不得覆蓋。用 `report` 彙整狀態。

本次續行使用 [逐筆重組工具](reconcile.py) 救回原批次已通過的記憶卡。工具只讀保存的原始回覆，逐張套用同一驗證。重試有合格版本時只補原先未通過的卡片。題庫型態、品質條件及已凍結的評分方法保持原設定。重組的來源和淘汰原因保存在 `reconciliation/`。

模式 A 是任務分流診斷，只用標記的任務類型選擇時間方法的操作分支。BM25、E5、RRF 和既有一跳方法保留原生分流。模式 B 由問題、實際對話脈絡及明示篩選主導，評分標記在檢索完成後才讀取。此版的獨立題為單輪，沒有預填對話錨點。舊標記將查詢屬性和前提更正保留為直接任務子型，分類統計採共同的任務家族，逐題結果仍保留原操作。

統計結果以實際分母呈現。標準答案在八跳以外時照常納入答案集合，截斷單獨歸因。來源字面核對及決策錯誤採離線代理指標。歷史 B20／B60 同時改變事件量、日期範圍與相似候選，屬歷史擴充比較。新資料的作者抽查可在獨立資料目錄找到，AI 核對及可能的後續作者裁決分開保存。
