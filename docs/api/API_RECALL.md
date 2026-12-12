# 檢索與對話 API

[文件索引](../README.md)

本文補充 [SPEC](../architecture/SPEC.md) 的實際介面。開發環境可從 /api/docs 查閱 FastAPI OpenAPI；
正式部署停用 Swagger。所有介面位於 `/api/v1`，使用同網域 Cookie 工作階段。

## 認證與錯誤

擁有者從工作階段決定，不接受前端指定。POST、PUT、PATCH、DELETE 使用 X-CSRF-Token；
登入寄碼及驗碼按既有登入契約處理。跨帳號資源404，登入失效401，CSRF失敗403，
編輯版本衝突409，輸入無效422，並行或頻率限制429，資料庫不可用503。

Python 入口固定單一 API process，模型共用並限制編碼並行；不要另以多 worker 啟動。

## 搜尋

`POST /search`：

```json
{
  "query": "清水寺的下一站",
  "trip_id": "optional-trip-id",
  "date_from": "2026-11-01",
  "date_to": "2026-11-03",
  "city": "京都",
  "category": "咖啡",
  "limit": 10
}
```

另可傳入 `photo_ids`，最多四張本人已完成解析的圖片。`query` 與 `photo_ids` 至少提供一項；
純空白且沒有圖片的查詢不接受。其他欄位皆可省略；limit 為1至50。日期必須有效且起點不晚於終點。
文字 `query` 上限 500 字元。
省略 `record_scope` 或填 `all` 會同時搜尋日常足跡與手記。使用 `standalone` 只查日常足跡，使用 `trip` 只查手記內的足跡及相簿。提供 `trip_id` 可限制在一本手記，不能同時指定 `standalone`。範圍條件在排名前生效，日常足跡不參與 NEXT 遍歷。

搜尋、對話訊息及背景對話請求預設啟用 `include_drafts`，可傳 `false` 只取得既有結果。相符的草稿以選填的 `draft_items` 回傳，內含 `id`、`source`（`quick_memory` 或 `trip_draft`）、`version`、日期、選填的 `trip_id`、狀態及目前可顯示的 `text`。過期或失效的對話引用省略內文。`draft_items` 獨立於正式排名、模型證據與 NEXT。

回應為 `{items, photo_items, clarification, vector_status}`：

- `items` 每筆格式為 `{event,score,reasons,relation}`，`event` 是既有 Event 格式，沒有相鄰證據時 `relation` 為 `null`。
- relation 為 `{anchor_id,direction,anchor_date,target_date}`，direction 是 next 或 prev。
- clarification 非空時，需要釐清問題範圍或使用者所指的足跡。
- vector_status 顯示向量可用性；無法使用模型時仍回傳 BM25 結果。
- photo_items 為圖片來源結果，每筆含 photo、score、reasons、可空的 `trip_id` 及選填 event；只在相簿中的照片可沒有事件。

`GET /events/{id}` 取得目前本人事件，額外提供可空的 trip_name。前端來源視窗必須重新讀取，
不可將先前搜尋快照當成目前紀錄。前端足跡詳情不顯示版本文字，API 的 version 仍用於更新衝突與來源驗證。
日常足跡引用的 `trip_id` 可為空。來源跳轉以事件 ID 及當前歸屬定位足跡；只有旅程相簿關聯時直接開啟手記。

照片回應的 `analysis.summary` 為繁體中文顯示摘要，生成標籤與不確定資訊也採繁中；OCR 與專有名稱保留原字。
英文摘要副本只供後端組合檢索文字，不納入公開照片 DTO；其他搜尋回應欄位保持不變。

### 選用時間檢索欄位

使用 `TEMPORAL_RECALL_ENABLED=true` 時，結構化搜尋可帶 `recall_status`、`recall_summary`、`range_complete` 和 `total_matches`。狀態值與助理訊息一致。`total_matches` 是指定範圍可確認的筆數，`range_complete=false` 表示顯示上限、搜尋界線或缺少欄位影響了完整性。缺省欄位可省略。

同時啟用 `TEMPORAL_RECALL_MULTI_ANCHOR_ENABLED=true` 時，搜尋與對話會分別核對同一本手記中的候選路徑。搜尋澄清仍透過既有欄位回傳，對話沿用 `recall_session` 及原有回饋動作。若數條路徑均支持相同答案，公開引用保留其中一條可核對路徑，內部保留其他路徑供比對。

結構化解析、兩階段探索及 Luna 擴寫沿用同一份回覆契約。啟用 Luna 後，直接回憶的搜尋結果可能因擴寫而調整順序。助理仍依原問題與本人手記驗證答案及引用。各設定見[回憶搜尋](../features/RECALL.md)。

起訖足跡查詢的 `temporal_evidence` 可帶選填的 `end_steps`，從目前結果到結束足跡，含兩端。`steps` 仍由起點到目前結果。`source=NEXT` 表示兩段路徑的相鄰邊均已核對。`position` 表示依手記位置核對順序。

啟用時間回憶或 Configuration B 後，AI 對話的 `POST /api/v1/conversations/{id}/messages` 與排隊的 `POST /api/v1/conversations/{id}/requests` 接受選填的 `recall_feedback`。填寫 `session_id`、`action`。事件確認、排除或撤回必須附對應的 `subject_id`。操作包括 `confirm_event`、`exclude_event`、`exclude_trip`、`restore_event`、`restore_trip`、`unknown`、`stop` 和 `new`。`new` 需附新問題，所有回饋均不可附圖。回饋仍需登入及 CSRF 驗證。

助手訊息可能帶有 `recall_session`，包含任務 ID、狀態、澄清次數、可操作候選和可撤回項目。候選使用版本化的私人事件引用，有記錄時提供到訪時間 `time`。回饋限於目前對話任務，伺服器會重新核對候選歸屬與版本。尚待確認的候選與答案引用分開提供。

能確認足跡而缺少使用者詢問的事實時，狀態可為 `insufficient_evidence` 並附搜尋結果或聊天引用。例如已找到餐館足跡，但手記沒有寫金額。客戶端可照常展示已確認的來源與不足說明。

搜尋項目與聊天足跡引用可帶 `temporal_evidence`。欄位包含 `source`（`position` 或 `NEXT`）、`anchor_id`、`trip_id`、`trip_version`、`direction`、`hops` 及 `steps`。`steps` 從錨點起按遍歷方向排序，每步有 `event_id`、`place_name`、`date`、`position` 與 `version`。多跳證據使用此選填欄位；既有 `relation` 保留一跳語意。歷史引用重新核對旅程版本、位置及實際足跡後才顯示目前路徑。

## 對話

| 方法與路徑 | 輸入 | 回應 |
| --- | --- | --- |
| POST /conversations | 選填 {title} | {id,title,created_at}，201 |
| GET /conversations | 無 | {items:[對話摘要]} |
| DELETE /conversations/{id} | 無 | 204 |
| GET /conversations/{id}/messages | 無 | {items:[訊息]} |
| POST /conversations/{id}/messages | `{content?,photo_ids?,review_photo_id?,recall_feedback?}` | 助理訊息 |
| POST /conversations/{id}/requests | 同訊息輸入，另須 `request_id` | 請求狀態，202 |
| GET /conversations/{id}/requests | 無 | {items:[近期請求狀態]} |
| GET /conversations/{id}/requests/{request_id} | 無 | 單筆請求狀態 |
| GET /usage/me | 無 | 目前帳號 UTC 當日的 `{date,requests,input_tokens,output_tokens,daily_limit,model}` |

前端使用 `/requests` 保存問題並輪詢回答；同步 `/messages` 保留相容介面。
`request_id` 是用戶端產生的 UUID，同一對話重送相同識別碼與內容不建立重複工作；
同一識別碼配不同請求內容回傳 409。必須提供文字 `content`、`photo_ids` 或有效的 `recall_feedback`，照片最多四張。
選填的 `review_photo_id` 只供明確指定重新查看圖片，不允許任意取得其他帳號的圖。

請求狀態為 `{id,conversation_id,status,created_at,updated_at,message,error}`。
status 是 queued、running、completed 或 failed；message 在回答保存後提供目前重新驗證的助理訊息，error 只提供可顯示的錯誤說明。
排隊或執行中的請求可在重新開啟原對話後取得；登入失效時須先重新登入。
請求已被接受後的處理失敗反映於狀態，不再透過原本的 POST 連線回傳同步錯誤。
completed 不代表回答一定有足夠證據，仍須檢查 message.status。

訊息結構為 `{id,role,content,status,citations,created_at}`。
另提供 `photos`、`photo_citations`、`trip_citations` 與 `answer_scope`，舊訊息預設為空來源清單及 memory。
`answer_scope` 是 image、memory、mixed 或 general；圖片描述可引用照片，個別到訪經歷仍須事件引用。
general 用於一般招呼等沒有旅程事實的回答，不顯示旅程證據標籤。
role 是 user 或 assistant；status 是 answered、insufficient_evidence、needs_clarification 或 unavailable。
citations 每筆為 `{event_id,trip_id,date,place_name,version,state,address,map_url}`，
state 是 current、changed 或 deleted。關係引用可額外保存 relation 證據；
讀歷史會重新核對事件版本及原本的相鄰關係，行程重排也可標示已變更。

`current` 引用從已驗證的足跡帶回 `address` 與 `map_url`。連結可取自儲存的分享網址，或以文字地址產生 Google Maps 搜尋網址。無可用連結時 `map_url` 為 `null`，來源變更或刪除後也不提供連結。前端可在每筆引用旁顯示地圖入口。

trip_citations 每筆為 `{trip_id,name,start_date,end_date,version,state}`；
用於手記名稱、日期與描述等旅程層級事實，不證明個別到訪或先後順序。
尚未新增事件的旅程可以被唯讀工具找到，不能因此補造足跡。

回答完成前必須重新驗證引用在本次證據內、仍屬本人且版本未變；
關係問題也重新驗證實際 NEXT／反向鄰接。任一引用無效時不保留原本有把握的回答。
指代追問以先前引用的獨立 Event ID 鎖定錨點，不能只依同名地點混合多次到訪。

不設每日次數上限。安全分類拒絕或並行名額不足的要求不新增訊息，處理結束時釋放名額。
首則問題自動產生標題，較舊內容採滾動摘要；詳見 [後端處理流程](../architecture/BACKEND.md)。

啟用 `ADAPTIVE_RECALL_B_ENABLED` 時，文字回憶沿用訊息、請求輪詢與引用格式。內部候選的短來源 ID 會轉為事件引用，回饋與續讀沿用選填的 `recall_session`。檢索或生成無法完成時可回傳 `needs_clarification`、`insufficient_evidence` 或 `unavailable`。

有效的 `confirm_event` 核對目前候選的身分、歸屬與版本後，即可將回憶狀態更新為 `confirmed`。確認請求沿用背景輪詢，並附回該筆足跡引用。

對可完整核對的指定站次或同日後續足跡，後端可回傳 `answered` 並附帶既有的 `temporal_evidence`。完整清單中的每次造訪都有自己的事件引用。
OpenAI 使用 Responses 結構化輸出、store=false；
回覆完成驗證後才顯示，不串流未驗證內容。

## 索引及內部評估介面

`GET /search/status` 回傳已登入帳號的事件向量索引計數 `{pending,ready,failed}`。

SearchService 提供 initialize、run_worker、process_pending、index_status、rebuild。
search 的 internal method 參數可指定 bm25/e5/rrf/next 供評估，預設 next；
internal anchor_id 只供已驗證的對話指代，不對 HTTP 呼叫者開放。

向量寫回及失敗標記都核對 owner_id 與事件版本；模型版本不相容的向量排除並重新排入。
失敗工作持久化，依冷卻時間重試，優先處理新待辦，避免單一失敗批次阻擋後續事件。
ANN 內先套用擁有者與有效索引狀態，以及支援的旅程／日期／城市／類別篩選，再取 Top-K。

## 前端狀態

非同步載入須綁定請求識別碼與目前資源；切換、刪除或重設後不得讓過期回應覆寫畫面。
尚未被 API 接受的問題失敗時保留草稿；已接受的請求依狀態恢復，不以網路錯誤推定工作已取消。
401 會清除過期工作階段，
但驗證碼錯誤的401仍留在驗碼表單。頁面支援窄螢幕、可見焦點與鍵盤分頁切換。
