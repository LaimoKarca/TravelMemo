# Docker 與 Cloudflare 部署

[文件索引](../README.md)

第一次自行部署請先看 [Cloudflare Tunnel 逐步教學](CLOUDFLARE_TUNNEL.md)，
包含網域替換、建立 connector 與公開路由；寄件設定見 [Gmail SMTP 教學](../operations/GMAIL_SMTP.md)。
下文說明正式網路、版本更新與回退指引。

正式部署與本機開發使用不同資料卷及私人設定。評估另用隔離資料庫，
不把 benchmark 或私人開發旅程搬到正式資料庫。需要人工試用時，可明確指定一個允許名單內的測試帳號，匯入[原創示範資料](../getting-started/DEMO_GUIDE.md)；不會取代其他帳號或既有手記。

## 入口與網路

公開網址以 `https://travel.example.com` 為例，Cloudflare Published Application 指向
`http://travelmemo-web:80`。專用 `travelmemo-tunnel` connector 保持獨立運作。

`deploy/compose.prod.yml` 建立 `travelmemo` 專案與 `travelmemo-net` 網路：

| 服務 | 網路位置 | 功能 |
| --- | --- | --- |
| connector | 與 Nginx allow 一致的固定位置 | Cloudflare Tunnel |
| web | Compose 指定的位置 | Nginx、Vue 靜態檔、API 反向代理 |
| api | Compose 指定的位置 | FastAPI，僅信任 web 的代理標頭 |
| neo4j | Compose 指定的位置 | 獨立持久資料卷 |

子網段需先核對不與既有 Docker/VPN 網段重疊。服務均不發佈主機 Port；web 僅允許 connector
及自身健康檢查來源。Nginx 以 Cloudflare 的來源 IP 覆寫 X-Forwarded-For，API 只信任 web IP。
API 停用正式環境的 OpenAPI 與 Swagger，Cookie 強制 Secure。

## 正式設定

在專案外的私人 `.env` 保存 ALLOWED_EMAILS、SESSION_SECRET、NEO4J_PASSWORD、SMTP 設定。
正式 SESSION_SECRET 與資料庫密碼獨立產生，不沿用開發資料庫。
SMTP 使用 Gmail 應用程式密碼；不將正式設定或 token 放進 Git/Docker image。
OPENAI_API_KEY 由正式 `.env` 傳給 API，未設定則 AI 顯示不可用，旅程管理與搜尋仍可使用。
Tunnel token 只給獨立 connector，不傳給 API。PUBLIC_URL 從 `.env` 讀取，Nginx 不綁死特定網域。

API 記憶體上限2048MiB、Neo4j1536MiB、Web128MiB，加上 connector128MiB，總上限約3.75GiB。
E5 僅載入一份、CPU最多兩個編碼執行緒、批次最多8筆。模型保存於 model-data 持久卷。

## 安裝與更新

建議目錄：`C:\path\to\travelmemo`。私人 `.env` 放在根目錄，固定版本的 GitHub source
archive 解壓縮到 `releases\<version>`，其下保留 repo 目錄。
從 release 的 repo 根目錄執行（填實際私人設定絕對路徑）。
既有站台升級前先依 [備份與還原](../operations/BACKUP_RESTORE.md)建立並驗證備份，記下原 RELEASE_ID。
若來源版本早於日常足跡功能，首次啟動會補齊既有足跡的擁有者關係、時區及搜尋範圍，必要時重建向量索引定義。資料量較大時，請等待健康檢查就緒。

```powershell
$env:RELEASE_ID = '<release-tag>'
docker compose --env-file 'C:\path\to\travelmemo\.env' -f deploy/compose.prod.yml config --quiet
docker compose --env-file 'C:\path\to\travelmemo\.env' -f deploy/compose.prod.yml pull neo4j
docker compose --env-file 'C:\path\to\travelmemo\.env' -f deploy/compose.prod.yml build
docker compose --env-file 'C:\path\to\travelmemo\.env' -f deploy/compose.prod.yml up -d --no-build --pull never --wait --wait-timeout 240
```

僅在首次安裝、模型權重尚未就緒或確認需要重建索引時，執行對應的維護命令。

```powershell
docker exec travelmemo-api-1 python main.py download-model
docker exec travelmemo-api-1 python main.py rebuild-index
```

首次建立網路後，把專用 connector 接上：

```powershell
$connectorIp = '<與 deploy/nginx.prod.conf allow 一致的 connector IP>'
docker network connect --ip $connectorIp travelmemo-net travelmemo-tunnel
```

若 connector 已連到該網路，不要重複執行；先 inspect 其網路位址。
API 及資料庫使用健康檢查控制啟動順序。容器設定 restart=unless-stopped。
Windows Docker Desktop 需先啟動，容器的 restart 原則才會生效。
可至 **Settings → General → Start Docker Desktop when you sign in to your computer**
開啟登入後自動啟動；此設定需要登入 Windows，不能單憑容器的 restart 原則保證未登入時也能恢復。
設定位置見 [Docker 官方文件](https://docs.docker.com/desktop/settings-and-maintenance/settings/)。

主機重新開機後，登入 Windows 並確認 Docker Engine 已啟動，再核對：

```powershell
docker ps --format '{{.Names}} {{.Status}}'
python deploy/check-public.py https://travel.example.com
```

若只需啟動先前停止的容器，可用原部署的封裝流程啟動現有容器；如需重建，使用部署時的映像標籤、私人環境檔及全部生效的 Compose 覆寫檔。
主機重新開機維護時，請先安排適當維護時段避免服務中斷。

## Configuration B 功能旗標

程式與公開範例預設關閉 Configuration B。站台的有效值取決於 API 容器設定。正式基礎 Compose 列舉會傳入的環境變數，單在 Compose 的 `--env-file` 設定 `ADAPTIVE_RECALL_B_ENABLED` 不會傳入 API 容器。

通過基礎服務驗收後，將下列內容併入站台的私人 Compose 覆寫檔。若站台已有映像或網路等覆寫，保留全部既有覆寫，僅新增或調整這一項。

```yaml
services:
  api:
    environment:
      ADAPTIVE_RECALL_B_ENABLED: "true"
```

從目前部署的原始碼根目錄執行。下例是只有一份站台覆寫檔的情況，多份覆寫時依原部署順序增加 `-f`。沿用站台目前的映像標籤或固定映像設定。

```powershell
$env:RELEASE_ID = '<目前部署的映像版本>'
$composeArgs = @('--env-file', 'C:\path\to\travelmemo\.env', '-f', 'deploy/compose.prod.yml', '-f', 'C:\path\to\travelmemo\site.override.yml')
docker compose @composeArgs config --quiet
docker compose @composeArgs up -d --no-build --pull never --no-deps --wait --wait-timeout 240 api
docker compose @composeArgs exec -T api python -c 'from backend.core.config import get_settings; print(get_settings().adaptive_recall_b_enabled)'
```

應用設定應顯示 `True`。回退功能時，將該覆寫值改為 `"false"`，用相同流程重建 API，核對 `False`、HTTPS 和就緒端點。單純重啟既有容器會沿用容器建立時的設定。備份、更新或重新建立容器時，也應沿用站台完整的 Compose 檔案組合。[Docker 容器環境變數](https://docs.docker.com/compose/how-tos/environment-variables/set-environment-variables/) · [Compose 覆寫順序](https://docs.docker.com/compose/how-tos/multiple-compose-files/merge/)

## 驗證與回退

核對 `docker compose ps`、API ready、外部 HTTPS、Secure Cookie、允許名單寄碼、資料隔離。
自動化測試應避免寄送未經要求的郵件；SMTP AUTH 可先單獨驗證，登入寄碼由使用者觸發。
公開檢查使用 `python deploy/check-public.py`，其 User-Agent 明確標示專案；Cloudflare 可能攔截
預設 Python urllib User-Agent 並回1010，這與來源網站故障不同。
如需回退程式，使用前一個 release 的原設定、覆寫及已保留映像，先確認資料卷相容性。資料庫格式不相容時，使用升級前備份執行對應還原程序。

**不要執行 `docker compose down -v`，也不要清理其他專案的容器、網路或資料卷。**
完整操作見 [備份與還原](../operations/BACKUP_RESTORE.md)，檢索與 AI 維護見 [回憶搜尋與 AI 對話](../features/RECALL.md)。
