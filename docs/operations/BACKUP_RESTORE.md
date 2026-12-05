# 備份、還原與版本回退

[文件索引](../README.md)

## 備份包含什麼

Neo4j 的 neo4j-data 資料卷保存使用者、登入工作階段、旅程、事件、對話、用量及向量。
照片另存於 media-data 資料卷；備份腳本會在停止 API 寫入後，同時封存資料庫及圖片。
還原時必須配對同一份備份的兩種封存，並確認圖片卷掛載至 API 的圖片目錄。
舊版備份若沒有圖片封存，只還原原有資料庫內容。
`deploy/backup.ps1` 暫停 API 與資料庫，建立包含 Neo4j system/auth 資料的離線 tar.gz，
寫入版本、映像資訊、節點數與完整性清單，然後恢復服務。
這段時間網站無法正常讀寫，請安排維護時段。

另行安全備份私人 `.env`、`.env.tunnel`、生效的 Compose 覆寫檔與服務商復原資訊；資料封存不包含它們。
模型權重可用 `python main.py download-model` 重新下載，不必與私人資料一起備份。
備份有完整私人資料及工作階段，請限制讀取權限，並存到主機以外的安全位置。

## 建立備份

`backup.ps1` 會以基礎 Compose 停止並恢復 API 與 Neo4j，沒有接收額外覆寫檔的參數。站台若以覆寫檔固定映像、開啟 Configuration B 或調整掛載，請使用已驗證且能保留實際部署設定的備份流程。執行前核對備份的服務停止和恢復步驟，備份後核對映像、有效旗標及就緒端點。

只使用基礎 Compose 的部署可從目前部署的原始碼根目錄執行，`-ReleaseId` 使用正在運行的版本標籤。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File deploy/backup.ps1 `
  -EnvFile 'C:\path\to\travelmemo\.env' `
  -ReleaseId '<目前版本標籤>' `
  -BackupDirectory 'C:\path\to\travelmemo\backups'
```

ExecutionPolicy 只對本次 PowerShell 程序生效，不修改主機的永久原則；若機構政策禁止執行，請遵守該政策。
腳本使用本專案正式 Compose 的容器名稱。不是同一部署結構時，先調整腳本再使用。
備份失敗時確認服務已恢復；不要只因存在 tar.gz 就當作成功，應同時取得 manifest 並做還原演練。

## 在隔離環境驗證還原

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File deploy/restore-drill.ps1 `
  -BackupPath 'C:\path\to\travelmemo\backups\<備份目錄>'
```

腳本核對資料庫與媒體封存的完整性清單，在獨立資料卷解包，並以 Docker internal 網路啟動同版 Neo4j。節點數核對通過後輸出 `RESTORE_DRILL_OK`，最後清理本次產生的資源。若要驗證照片引用與畫面，需另以隔離的 API 掛載成對的新資料卷，核對照片與縮圖能透過授權帳號開啟。
不會覆寫正式卷，也不對外發布 port。為了在隔離環境查驗，測試容器會關閉 Neo4j 認證。
不要把這個設定用於正式服務。

還原容器使用 internal 網路，提供啟動所需的網路介面，同時不提供外部路由。
跨主機還原前須先取得 manifest 記錄的同版映像，核對映像 ID，並調整備份路徑。
節點數只能作基本完整性檢查；重要資料還應登入核對旅程、事件順序、對話與來源。
驗證指定測試旅程時，可加上 `-ExpectedTripId '<旅程 UUID>' -ExpectedEventCount 2`，
腳本也會核對該旅程的事件數與 NEXT 連線數。

## 正式災難還原

1. 保留目前故障資料卷與容器資訊，停止 API 與 Neo4j，避免還原期間有寫入。
2. 核對備份完整性、版本與私人設定，先執行隔離演練。
3. 將同一批備份的資料庫與媒體封存分別還原到**新資料卷**，沿用 `restore-drill.ps1` 的解包及權限步驟。
4. 在站台的私人 Compose 覆寫檔中，將 `neo4j-data` 及有媒體封存時的 `media-data` 各自指向對應的新資料卷。兩者均設 `external: true` 及實際的 `name`，並保留原卷供回退。
5. 使用備份對應版本、私人環境與完整 Compose 設定啟動，核對有效功能旗標、健康檢查、登入、旅程及照片來源。
6. 如需失效舊登入工作階段，另行更換 SESSION_SECRET 並重建 API 容器。

正式資料卷切換屬於人工維護操作，請先核對卷名與備份，勿把演練腳本改成覆寫原卷的捷徑。

## 應用版本回退

保留上一版來源目錄、映像標籤與升級前備份。切回上一版原始碼目錄，使用原映像標籤、對應的私人設定與完整 Compose 覆寫。若資料結構不相容，需從升級前備份還原到新卷。只需關閉 Configuration B 時，使用[功能旗標回退](../deployment/DEPLOYMENT.md#configuration-b-功能旗標)。
不要直接讓舊程式操作尚未確認相容的新 schema。

**不要使用 `docker compose down -v` 或 Docker volume prune 清理正式部署。**
