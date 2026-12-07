# TravelMemo｜正式題庫 v1

100 道問句已定稿，作者盲審可開始。20 位虛構旅人共有 40 本手記。先完成第一階段的十批匿名問句，再開啟手記核對。每批可在 ChatGPT 用自然語言回答，後續協助保存原話及轉成審核表。[作者盲審操作](author-review/README.md) · [第一階段第 1 批](author-review/packets/a/01/questions.md)

正式評測需要完整的作者審核、排除紀錄及題庫與方法封存。現有評分器只接受既有開發組。[八方法協定候選](../formal-methods/PROTOCOL.md) · [方法清單](../formal-methods/formal_method_manifest.json) · [20 題開發驗證](../formal-methods/DEVELOPMENT.md)

## 生成與用量

先保存 Luna 原始手記，再將手記裁切為指定筆數與順序。兩種密度共用事件身分，20 筆取自兩本手記各 10 筆核心足跡，60 筆保留同一旅人的 40 筆額外足跡。28 本手記的原始筆數不是 30，依固定規則選取。85 個時間欄位依紀錄順序使用合成研究時刻。原始回覆、所選位置與正規化時間另存。記憶卡封存後，每個 Luna 寫題請求只含一張卡。所有定稿問句完成後才開始預核對。

OpenAI 於預核對階段以 HTTP 400 拒絕一筆請求，未回傳可核實的 token 用量。共享帳本因此停止後續付費呼叫。本輪共 167 次，取得 166 次可核實用量。已核實部分為 133,025 輸入及 191,386 輸出 token，按標準未快取費率約 **US$0.1090**。含保守輸入費率與該筆未核實請求的保留額，帳本承諾額為 **US$0.1163**。費用以 API 用量換算。[用量摘要](restricted/usage-summary-167.json)

## 目前品質檢查

100 題的規劃分層符合配額，含 30 道三聯對照與 70 道獨立情境，共 80 個基礎情境。程式未發現非精確題帶入完整地名、內部事件 ID，或達預設門檻的近重複。詞彙檢查是診斷，問句自然度、實際 A／B 目標及可答性須由作者確認。

中止前保存 11 批預核對回覆。離線驗證保留 **7／100 筆** 20 筆密度標記，60 筆密度有 **0／100 筆** 可用標記。遭拒的標記以引錯足跡或欠缺可驗證來源為主。兩密度之間沒有完整成對的預核對可估穩定性。比對工具會標示缺少的預核對，作者可依兩種密度逐批完成自己的判斷。品質、預核對與來源檢核的明細等盲審填答結束後再查看。[部分品質報告](partial-precheck/quality.json) · [核對來源與排除紀錄](partial-precheck/validation.json)

## 重現與正式封存

本機可獨立檢查盲審進度及生成預算。下列都是本機命令。

```powershell
$study = 'data/research-v2/next-stage/natural-recall/formal-v1'
$python = '.\.venv\Scripts\python.exe'
& $python -B -m experiments.recall_v3_formal preflight
& $python -B -m experiments.recall_v3_review --study $study status
```

保存全部作者判斷後，才執行差異比對及人工確認。需要重寫或排除的問句保留原稿及處置紀錄。取得正式啟動授權後，按已封存協定在有效題目上執行一次，以前的資料與開發排名各自保存。

[返回研究索引](../README.md)
