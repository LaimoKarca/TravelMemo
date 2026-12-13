# 操作與排錯

[文件索引](../README.md)

需要為指定測試帳號準備手記與提問範例時，使用[示範資料與功能試問](../getting-started/DEMO_GUIDE.md)的 `seed-demo` 操作；一般啟動不會自動匯入資料。

## 設定與帳號

本機 Python 應用從根目錄 `.env` 載入設定，執行時的環境變數優先。Docker 部署透過 Compose 傳入容器設定。更新正式環境時，應保留完整覆寫並重建對應容器。[部署及功能旗標](../deployment/DEPLOYMENT.md#configuration-b-功能旗標)
`ALLOWED_EMAILS=a@example.com,b@example.com` 以逗號分隔，不分大小寫。
調整後重啟 API。已移除信箱的既有工作階段會於後續請求失效；資料不會自動刪除。
登入錯誤不顯示信箱是否在名單內。新碼使舊碼失效；驗證失敗次數會保存，不因回傳錯誤而回滾。

可在私人環境設定 `ADMIN_EMAIL`，填入 `ALLOWED_EMAILS` 內的唯一管理員信箱。管理員從工作區的「管理」新增或撤銷資料庫邀請。此操作立即生效。設定檔中的信箱在管理介面只供查看。撤銷及重新邀請後，先前的驗證碼與 Cookie 均不可再用。

`SESSION_SECRET` 至少 32 字元；可用 `python -c "import secrets; print(secrets.token_urlsafe(48))"`
產生。變更秘密會使工作階段與未使用驗證碼失效。
驗證碼預設 600 秒、重寄 60 秒、最多五次猜測。寄碼每信箱每小時五次、每 IP 二十次；
驗證每 IP 每小時一百次。冷卻期或超限被拒的要求不再扣寄碼額度。已受理的要求即使不符合資格或投遞失敗仍計入。

工作階段預設七天。Cookie 為 HttpOnly、SameSite=Lax；登出需要 `/auth/me`
回傳的 CSRF token，前端僅在記憶體中保存。API 不信任任意 Forwarded header。
正式代理只信任專案內的 Web IP，來源 IP 由 Cloudflare 經 Nginx 傳遞；設定見部署文件。

## SMTP

使用 Gmail 時，請依 [Gmail SMTP 逐步教學](GMAIL_SMTP.md)設定 Google 兩步驟驗證、
應用程式密碼與 `.env`，並驗證實際收件。公開網站設定見 [Cloudflare Tunnel 教學](../deployment/CLOUDFLARE_TUNNEL.md)。

本機使用 Mailpit，`SMTP_HOST=localhost`、`SMTP_PORT=1025`、`SMTP_TLS=none`，
帳密留空，信件只留在本機開發收件箱。寄件者可用預設 example.com 測試地址。

真實服務通常設定 `SMTP_TLS=starttls` / port 587 或 `SMTP_TLS=ssl` / port 465，
依供應商設定 `SMTP_USER`、`SMTP_PASSWORD`、`SMTP_FROM`。部分服務需要應用程式密碼或寄件網域驗證。
帳密僅填本機 `.env`。正式設定前不宣稱外部郵件投遞已驗證。

若要在本機開發時攔截信件進行除錯，可執行 `powershell -File deploy/start-dev.ps1 -CaptureMail`；此指令僅在啟動程序中覆寫 SMTP 環境變數導向 Mailpit，停止該程序後不影響 `.env` 設定。

OpenAI 預設模型設定為 `gpt-6-luna`，API Key 保留在 `.env`。錄音轉文字預設使用 `gpt-transcribe`。自架 API 容器內需有 `ffprobe`；正式 Compose 將錄音放在私有暫存卷，與照片卷及媒體備份分開。成功轉錄後清除音檔，失敗音檔最多保存 24 小時供重試。

正式 Compose 預設將模型用量寫到私有的 `model-usage-data` 卷。以 `MODEL_USAGE_LOG_PATH` 指定本機 JSONL 路徑；留空可關閉。紀錄只含實際模型呼叫的時間、用途、耗時、狀態及可取得的用量，不含輸入內容、輸出或憑證。
對話與引用操作見 [回憶搜尋與 AI 對話](../features/RECALL.md)。本版支援文字手記及圖片解析，
圖片保存限制、相簿與看圖搜尋見 [圖片手記](../features/PHOTOS.md)。

`APP_ENV=production` 要求 HTTPS `PUBLIC_URL`、`COOKIE_SECURE=true`、非空允許名單、
已設定 SMTP 及加密 SMTP。不要將開發 Mailpit 或 Neo4j Browser 暴露到網路。
更完整 Docker / Cloudflare 部署與備份還原見 [部署說明](../deployment/DEPLOYMENT.md) 與 [備份與還原](BACKUP_RESTORE.md)。

## 啟停與資料

本機 API 從專案根目錄執行 `python main.py serve`，Ctrl+C 停止。前端從 `frontend/` 執行 `npm.cmd run dev`。
開發容器：`docker compose --env-file .env -f deploy/compose.dev.yml stop` 暫停，
`up -d` 恢復。`down` 移除容器但保留 Neo4j 卷；勿加 `-v`，那會刪除資料。
不要刪除其他專案的容器或資料卷。

Neo4j 密碼透過 `.env` 初始化；既有資料卷不會因改 `.env` 而重設資料庫密碼。
第一次啟動需要下載映像及等待 Neo4j 就緒。初始化命令可重複執行，建立唯一性約束。
所有 AuthRecord 以唯一 key 保存 JSON 狀態；OTP 與工作階段僅保存不可直接還原的驗證資料。
使用資料庫鎖將狀態轉換序列化，避免同碼平行兌換。到期記錄每小時清理。

## 排錯

- `check-config` 失敗：核對必要秘密長度、TLS 選項與正式環境要求。
- API 啟動失敗：確認 Docker Desktop 已啟動、Neo4j 已就緒與帳密正確；無資料庫時不切換記憶體保存。
- 寄碼 202 但未收到信時，確認邀請資格與垃圾郵件，再查 API 日誌的 `OTP delivery failed`、SMTP 主機、TLS、帳密與寄件者資格。寄信在回應後由同一程序執行，服務中斷不會自動補寄，冷卻結束後可重新申請。即使開發環境也不可在明文 SMTP 連線登入。
- 登入 401：確認最新驗證碼、期限與錯誤次數；要求新碼後舊碼無效。
- 429：等待限制視窗結束，不需清除資料庫。
- 登出 403：重新整理取得目前工作階段的 CSRF token。
- Ready 503：回應只列出資料庫可用性與 SMTP 是否有設定，不保證真實信箱投遞。
- 對話暫時沒有回答：回原對話查看請求狀態，先確認網路、登入與 API 是否可用；不要因關閉頁面就重新建立相同問題。
- 潤飾失敗：原文會保留。先確認內容非空且不超過一萬字元，以及 OpenAI 設定與並行服務是否可用。
- 手機主畫面仍是舊圖示：瀏覽器可能保留舊捷徑快取，可移除該捷徑後重新加入；不需刪除旅程資料。

正式部署請填入自己的信箱、SMTP、網域與 Tunnel token；AI 對話另需 OpenAI Key。
備份、隔離演練及版本回退見 [備份與還原](BACKUP_RESTORE.md)。
