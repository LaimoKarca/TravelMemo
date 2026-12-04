# 測試

從專案根目錄、已安裝開發依賴的 Python 環境執行。

```sh
python -m pytest --collect-only -q
python -m pytest -q
```

| 位置 | 驗證內容 |
| --- | --- |
| `unit/` | 單一模組的判讀、資料處理、模型介面與研究工具行為。 |
| `integration/` | 應用路由、服務協作，以及需獨立 Neo4j 或 SMTP 的測試。 |
| `regression/` | 回憶回答的證據與發布契約、歧義處置及公開文件的連結。 |
| `fixtures/` | 合成資料、登入、記憶體儲存與編碼器替身等共用測試工具。 |
| `e2e/` | 在瀏覽器操作登入、旅程及編輯的 Playwright 函式。測試信件由本機 Mailpit 接收。 |

一般測試使用替身。資料庫整合測試需先指定可丟棄的資料庫與捕捉信件的 SMTP；部分情境須使用空資料卷。請依各測試的 opt-in 設定選擇環境，例如 `TRAVELMEMO_INTEGRATION` 或對應案例的測試 URI。具體設定見[開發檢查](../docs/getting-started/GETTING_STARTED.md)。

前端測試和元件放在同一個 feature 或 UI 目錄。在 `frontend/` 執行：

```sh
npm ci
npm test
npm run typecheck
npm run build
```

[文件索引](../docs/README.md)
