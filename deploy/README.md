# 部署與維運入口

以下指令從專案根目錄執行。開發環境使用 [compose.dev.yml](compose.dev.yml) 啟動 Neo4j 與 Mailpit；正式服務使用 [compose.prod.yml](compose.prod.yml)、[API 映像](Dockerfile.api)、[Web 映像](Dockerfile.web) 與 [Nginx 設定](nginx.prod.conf)。

| 工作 | 入口 |
| --- | --- |
| 啟動開發環境 | [本機啟動指南](../docs/getting-started/GETTING_STARTED.md)、[start-dev.ps1](start-dev.ps1) |
| 設定 HTTPS 入口、私人環境檔及 Configuration B | [Cloudflare Tunnel](../docs/deployment/CLOUDFLARE_TUNNEL.md)、[部署與更新](../docs/deployment/DEPLOYMENT.md)、[功能旗標與回退](../docs/deployment/DEPLOYMENT.md#configuration-b-功能旗標) |
| 檢查站台及信件設定 | [check-public.py](check-public.py)、[check-smtp.py](check-smtp.py) |
| 驗證版本 | [verify-release.py](verify-release.py)，僅在指定的隔離環境使用合成帳號測試 |
| 備份、隔離還原與映像回退 | [備份與還原](../docs/operations/BACKUP_RESTORE.md)、[backup.ps1](backup.ps1)、[restore-drill.ps1](restore-drill.ps1) |

部署前可先核對 Compose 是否能解析所選設定，`--quiet` 避免把設定值印出。已有站台覆寫時，按原部署順序補上全部 `-f`。

```powershell
$configFile = Read-Host '私人環境檔的絕對路徑'
docker compose --env-file $configFile -f deploy/compose.prod.yml config --quiet
```

版本切換前保留現行映像與設定，在維護窗口建立成對的資料庫、媒體備份，使用獨立卷完成還原驗證。先驗收基本服務，再依部署授權啟用選用功能。

[文件索引](../docs/README.md)
