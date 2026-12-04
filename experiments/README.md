# 檢索實驗

公開實驗可從專案根目錄執行。先依[開發指南](../docs/getting-started/GETTING_STARTED.md)準備 Python 環境及本機 E5 權重，再依所需的資料與評估層級選擇入口。

| 目錄 | 輸入與用途 |
| --- | --- |
| `mobility/` | 固定的東京公開資料。以 `python main.py evaluate` 比較文字、向量及圖排序。 |
| `fuzzy_recall/` | 繁體中文合成回憶題庫的準備、檢索、消融與助理評估。公共範例見[合成題庫](../examples/demo/fuzzy-recall.json)。 |
| `natural_recall/` | 自然回憶題本、有限記憶卡、證據審查與離線評分。重現特定版本需備妥該版本的輸入與標記。 |
| `evaluation/` | 已知事件的排名指標與助理回覆的來源支持評估。 |
| `common/` | 固定資料的向量快取及明確啟動模型實驗時的預算記錄。 |

例如，`python -m experiments.fuzzy_recall.fuzzy_evaluate --help` 可查看合成題庫的輸入、分組及輸出參數。全套指令、各實驗的分母與資料來源見[檢索評估與重現](../docs/research/EVALUATION.md)。

重現歷史研究時應使用對應版本的題目、Prompt、Schema、執行程式與評分協定。研究版 Configuration B 的成績只適用於當時的配置；產品版另外包含任務狀態、權限檢查及確定性答案回復。原始輸入與封存清單保留唯讀，新的輸出寫入個別的私人執行目錄。開發回歸使用本機權重或已保存的模型回覆，實際模型呼叫須另行啟用並指定預算。

[文件索引](../docs/README.md)
