# TravelMemo P5.1／P5.5 研究工作區

[既有 53 題作者裁決](../p51-repair-v1/README.md) · [P5 稽核](../formal-v1/p5-audit/v1/README.md) · [固定時窗與樣本協定](methods/README.md)

P5.1 保存優先五題的改寫、兩種歷史範圍標記及其他 48 題的分群。P5.5 的試點使用獨立虛構旅人。兩套流程的產物均在 Git 忽略目錄。現有 v1、v2、formal-v1、正式站與原方法封存保留原樣。

## Sol 執行順序

1. 每位虛構旅人先定兩段各三天的排程及 60 個穩定事件 ID。Sol 依序撰寫精確內容，手記通過地區、日次、鐘點及段落重複檢查才封存。
2. 手記生成有限回憶卡，每位六張。只有卡片的三項允許欄位進入單題生成。題號、全部手記、標準答案與前次不合格原文都不傳給出題者。
3. 每種資料密度分兩個獨立 Codex 工作階段讀取定稿問句及適用日誌。核對事件範圍、前後邊、目標集合與引用原句。重疊程度及內容缺漏保留供證據核對；兩輪 AI 同意仍屬 AI 判讀。
4. 品質階段獨立閱讀問句。資料欄位及字面核對由程式執行，自然度、真正歧義及事實是否由原句支持仍屬語義判讀。候選包含各層及暫不納入主分析的原因。每個階段保留一次初稿，最多三次修復。跨階段的語義重做應另立候選版本，保留既有生成紀錄。

出題及證據核對均透過 [Sol CLI 執行器](sol_runner.py) 啟動新的唯讀工作階段。執行器限現有 ChatGPT 登入，指定 `gpt-6.2-sol`，移除 API 金鑰環境並核對受支援的回應與工具紀錄。CLI 提供模型資訊時另存實際回傳，缺值則標記 `requested_only`。在研究工具中不配置付費 API 路徑。

每位旅人的 F20 固定每本 10 筆，與 F60 共用兩本手記的日期和最早、最晚時刻。主要核心案例的合法路徑及共同足跡不可改動。新增干擾若改變標記或可答性，另留在品質報告的敏感度層。舊 B20／B60 延長可觀察日期，因此單列旅遊歷史擴充。

12 位合成開發旅人的 24 本手記已復驗。F20 共 240 筆，F60 共 720 筆，兩版日期範圍一致。共通足跡除由各版重新編排的位置外逐欄相同。手記匯出是開發用快照，與題目和證據標記分開。 [F20 手記](runs/dev/diary-export/F20.json) · [F60 手記](runs/dev/diary-export/F60.json) · [匯出清單](runs/dev/diary-export/manifest.json)

## 重現

從專案根目錄執行。開發試點初始化已完成時，直接續跑有缺項的階段。

```powershell
$solStudy = 'data/research-v2/next-stage/natural-recall/sol-core-v1'
$runner = Join-Path $solStudy 'pipeline.py'
$python = '.\.venv\Scripts\python.exe'
& $python -B -m pytest -q -p no:cacheprovider (Join-Path $solStudy 'test_pipeline.py') (Join-Path $solStudy 'test_sol_runner.py')
& $python -B $runner --cohort dev status
& $python -B $runner --cohort dev verify-diaries
& $python -B $runner --cohort dev quality
& $python -B $runner --cohort dev run-cohort --workers 3 --timeout 300
& $python -B $runner --cohort dev pilot-gate
```

`status`、`verify-diaries`、`quality` 和 `pilot-gate` 可離線執行。只有 `run-stage`、`run-owner` 和 `run-cohort` 會從現有 Codex 額度執行。成功階段續跑會沿用已封存結果。已完成但中斷於匯入的輸出會先驗證憑證，復用原請求結果。規則修正可用 `revalidate-stage` 離線重驗先前因時間措辭檢查被拒的輸出，保留原拒絕記錄。沒有終態憑證的工作須先確認程序已結束。

12 位開發旅人的完整流程通過後才建立候選封存組。以 52 位／156 道有效核心為目標，最多 70 位候選旅人。樣本達標且各層足夠後才產出候選 seal 及 15 題盲抽查包。正式標準答案、協定與啟動授權仍為獨立關卡。

## 檔案

| 檔案 | 用途 |
| --- | --- |
| [pipeline.py](pipeline.py) | 命令入口、階段交接、事件與證據核對、候選封存與抽查組裝 |
| [contracts.py](contracts.py) | 允許欄位、結構化輸出及各階段指令 |
| [sol_runner.py](sol_runner.py) | ChatGPT 驗證、模型指定、隔離執行及嘗試憑證 |
| [test_pipeline.py](test_pipeline.py) | 固定時窗、路徑、洩漏、引用與重試測試 |
| [methods](methods/README.md) | 20 個百分點效果、群集模擬及成本假設 |
