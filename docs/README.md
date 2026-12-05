# TravelMemo 文件索引

[專案首頁](../README.md)

這裡列出全部公開說明文件。操作與 API 文件描述現行產品，部署文件描述自架設定，研究文件標明各實驗適用的資料與配置。

## 開始使用

| 文件 | 用途 |
| --- | --- |
| [專案首頁](../README.md) | 專案介紹、功能總覽、技術架構與研究基礎 |
| [本機開發與啟動](getting-started/GETTING_STARTED.md) | 安裝環境、虛擬環境、Mailpit、前後端啟動與開發檢查 |
| [Gmail SMTP](operations/GMAIL_SMTP.md) | Google 兩步驟驗證、應用程式密碼與寄件設定 |

## 功能操作

| 文件 | 用途 |
| --- | --- |
| [前端介面說明](architecture/FRONTEND.md) | 手記、足跡、搜尋、AI 與手機操作，以及前端目錄和共用元件 |
| [回憶搜尋與 AI 對話](features/RECALL.md) | 查詢線索、來源引用、多輪追問、模型及索引維護 |
| [圖片手記與看圖回憶](features/PHOTOS.md) | 相簿、拍照與圖庫、自訂封面、圖片理解及聊天附圖 |

## 部署維護

| 文件 | 用途 |
| --- | --- |
| [Cloudflare Tunnel](deployment/CLOUDFLARE_TUNNEL.md) | 首次建立網域路由、connector 與 Docker 網路的逐步教學 |
| [部署與更新](deployment/DEPLOYMENT.md) | 正式部署架構、Compose、版本更新及 Configuration B 的開關與回退 |
| [操作與排錯](operations/OPERATIONS.md) | 允許名單、設定、啟停、登入與 SMTP 常見問題 |
| [備份與還原](operations/BACKUP_RESTORE.md) | 資料備份、完整性核對、隔離演練與還原步驟 |

## 架構與 API

| 文件 | 用途 |
| --- | --- |
| [SPEC](architecture/SPEC.md) | 系統範圍、技術決策與核心功能架構 |
| [領域詞彙](glossary/GLOSSARY.md) | User、Trip、Event、Place、NEXT 等資料概念 |
| [後端處理流程](architecture/BACKEND.md) | 資料與模型流程、足跡草稿、持久對話、工具、安全分流及上下文壓縮 |
| [登入 API](api/API_AUTH.md) | 驗證碼、工作階段、登出及健康檢查契約 |
| [旅程 API](api/API_TRAVEL.md) | 旅程、日常足跡、收進手記、順序關係、足跡草稿與文字潤飾契約 |
| [檢索與對話 API](api/API_RECALL.md) | 搜尋、可接續的對話請求、引用、圖片與索引介面 |

## 示範與評估

| 文件 | 用途 |
| --- | --- |
| [示範資料與功能試問](getting-started/DEMO_GUIDE.md) | 匯入原創繁中手記、圖卡與功能題庫，逐題核對預期依據 |
| [檢索評估](research/EVALUATION.md) | 繁中合成題庫、四種方法比較、精確向量與 ANN 的重現方式 |

## 開發與維護入口

| 文件 | 用途 |
| --- | --- |
| [後端模組](../backend/README.md) | 從應用工廠追蹤各領域的責任、資料及依賴 |
| [實驗工具](../experiments/README.md) | 選擇資料、評估模組與離線重現方式 |
| [測試指南](../tests/README.md) | 查找單元、整合、回歸及瀏覽器測試的執行條件 |
| [部署工具](../deploy/README.md) | 查找 Compose、部署檢查、成對備份與還原入口 |
| [Agent 開發指引](../AGENTS.md) | 開發前的閱讀順序、資料邊界與變更驗證方式 |

示範用的原創內容與圖卡位於 [examples/demo](../examples/demo/)。私人參考資料與驗收紀錄保存在公開儲存庫以外。
