# TravelMemo 開發指引

1. 從[專案首頁](README.md)與[文件索引](docs/README.md)確認功能和操作契約。
2. 修改後端前，讀[模組分工](backend/README.md)和對應 API 文件；修改 Vue 功能前，讀[前端架構](docs/architecture/FRONTEND.md)。涉及模型或檢索時，另讀[回憶搜尋與對話](docs/features/RECALL.md)和[研究工具入口](experiments/README.md)。
3. 依[測試指南](tests/README.md)選擇檢查範圍。部署與資料卷操作依[部署入口](deploy/README.md)進行。

## 模組與介面

`main.py` 提供 CLI；`backend.app:create_app` 組裝路由、服務和背景工作。將更動放在負責該功能的 package，前端沿用 `frontend/src/features/`。調整可觀察行為時，同步更新公開 API 文件、功能說明及對應測試；新增公開說明後更新文件索引。

## 回憶與研究

研究版 Configuration B 包含固定的回答 Prompt、Schema、檢索與驗證契約。產品另行管理候選回饋、使用者確認與可由有效來源獨立證明的答案回復。保留兩者的版本及評估層級。歷史題庫、評分協定、模型輸出、原路徑與雜湊清單須保留原貌；新實驗使用獨立輸出目錄。離線回歸優先使用合成資料及封存回覆，任何付費模型驗收須先取得範圍與預算授權。

## 資料與部署

服務端從登入工作階段取得擁有者；在回傳或送入模型前核對所用事件、照片及引用的權限、版本與範圍。測試資料庫和媒體卷使用隔離環境。公開提交前逐檔檢查 staged diff；私人設定、憑證、使用者資料、模型權重、驗收回條與研究封存留在 Git 之外。

正式版本切換與新功能啟用分別放行。依[備份與還原](docs/operations/BACKUP_RESTORE.md)建立當期成對備份、驗證可還原性，並保留可啟動的舊版本。
