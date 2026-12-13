<h1 align="center">TravelMemo</h1>

<p align="center">
  <strong>記得去過哪裡，也記得那天為什麼笑。</strong><br>
  可自架的 AI 旅遊日記，支援語音筆記、照片搜尋與旅行時間軸。<br>
  A self-hosted travel journal with voice notes, photo search and AI recall.
</p>

<p align="center">
  <a href="https://raw.githubusercontent.com/LaimoKarca/TravelMemo/main/docs/media/travelmemo.mp4">
    <picture>
      <source media="(prefers-reduced-motion: reduce)" srcset="docs/media/still.png">
      <img src="docs/media/preview.webp" width="896" alt="快速記憶示範，從口述到 AI 整理成草稿。點圖開啟 46 秒產品短片">
    </picture>
  </a>
</p>

<p align="center">
  <a href="docs/media/travelmemo.mp4"><strong>▶ 46 秒產品短片</strong></a>　·　
  <a href="docs/getting-started/GETTING_STARTED.md">快速啟動</a>　·　
  <a href="docs/getting-started/DEMO_GUIDE.md">試用示範資料</a>　·　
  <a href="docs/README.md">文件索引</a>
</p>

## 「上次拜完月老，我們去哪裡吃飯啊？」

TravelMemo 是一款可自行部署的私人旅行手記 Web App。旅行時，用手機錄一段語音，AI 就會把口述整理成草稿。過了一陣子，忘了店名也沒關係。打開 TravelMemo，像問同行的朋友一樣問它，再點開來源看看當天的手記。

<details>
<summary><strong>看影片裡的答案</strong>　那天吃了什麼？</summary>

**湯棧公益店的火鍋。** 從樂成宮出發，沿著手記裡的足跡順序，就能找到那一餐。若同一座廟去過好幾次，你還可以補充線索，或排除記錯的那次。

</details>

<details>
<summary><strong>再問一句</strong>　那天還有什麼趣事？</summary>

朋友連求了三次紅線，一次都沒求到。這種小事藏在心得裡，回頭翻到時，往往比餐廳名字更值得傳給朋友。

</details>

## 功能介紹

| 旅途中 | 回家後 | 想分享時 |
| :--- | :--- | :--- |
| **說幾句就好** | **從片段找回那一天** | **寄一張旅行小卡** |
| 停止錄音後自動轉錄、整理。沒空確認地點，先留在草稿裡。 | 用照片、關鍵字或前後行程搜尋。回憶助理附上可點開的足跡來源。 | 挑一張照片、寫下心得，把單筆足跡做成 PNG，自己決定是否附上地址。 |

<details>
<summary>展開完整功能清單</summary>

| 功能 | 說明 |
| --- | --- |
| 私人旅程手記 | 建立與編輯旅程名稱、日期範圍、時區與描述，按關鍵字、年份與旅程狀態找手記 |
| 到訪紀錄 | 保存日期、選填時間、地點、城市、類別、地址與心得 |
| 旅程時間軸 | 依旅程時區判定旅行狀態，旅行中由新到舊，未出發與已結束由舊到新，支援足跡搜尋及城市／類別篩選 |
| 重複到訪 | 同一地點可被多次造訪，每次都保留獨立紀錄 |
| 行程順序關係 | 用 Neo4j 的 NEXT 關係保存「紀錄中的下一站」 |
| 日常足跡 | 快速記下散步、看夕陽等單次到訪，可隨時補照片或收進手記 |
| 信箱驗證碼登入 | 以允許名單與郵件驗證碼控制登入，各帳號資料私有 |
| 編輯衝突提示 | 不同分頁同時修改時提示衝突，避免覆蓋新資料 |
| 混合回憶搜尋 | 以 BM25 與多語 E5 向量檢索找回不完整線索中的事件，支援旅程、日期、城市及類別篩選 |
| 上一站／下一站查詢 | 依有向圖關係尋找相鄰紀錄，保留跨日日期脈絡；有歧義時先澄清 |
| AI 多輪對話 | 參照對話中的事件來源追問，回答附可點擊引用，並顯示已變更或已刪除的來源 |
| Configuration B 文字回憶 | 站台可選用範圍優先取證、候選確認與排除，以及有合法 NEXT 證據的站次與同日清單回復 |
| 自然開啟對話 | 直接輸入問題，自動建立對話與摘要標題，歷史紀錄可收合 |
| 可接續的 AI 回覆 | 問題由伺服器保存及處理，斷線或離開頁面後可回原對話取得結果 |
| 手記查找工具 | 助理可唯讀查詢自己的旅程與事件；尚未新增足跡的旅程也能查閱 |
| AI 隨筆潤飾 | 依原稿整理旅行隨筆與心得，預覽後套用，也可保留或復原原文 |
| 快速記憶 | 點擊麥克風錄音，停止後自動送到「草稿」轉錄及整理。也可以先寫文字，日後再選擇是否轉存足跡 |
| 足跡分享 | 將單筆足跡製成含首頁網址的 PNG 或複製分享文字，照片與地址可自行選擇 |
| AI 幫我記 | 描述一天去了哪裡，AI 整理成可修改、勾選的足跡草稿，確認後批次加入目前手記 |
| 有限上下文記憶 | 近期原文搭配較舊對話的滾動摘要，控制每次送給模型的內容大小 |
| AI 安全分流 | 規則與模型分類攔截明顯攻擊，回答前驗證來源與資料權限 |
| 圖片手記 | 預設收合的旅程相簿、自訂封面與到訪事件附圖，支援手機拍照及圖庫上傳 |
| 看圖回憶 | 自動整理圖片摘要與可見文字，用圖片搜尋旅程、在對話中附圖及查看來源 |
| 自架與資料維護 | Docker 部署、Cloudflare HTTPS 入口、索引重建、備份與隔離還原演練 |
| 手機主畫面入口 | 提供專用應用圖示，可從瀏覽器加入主畫面；資料存取仍需網路 |

時間不詳可以留空；系統不會補造精確時間。NEXT 表示下一筆已記錄的到訪，
不代表途中沒有其他未記錄的活動。

</details>

## 如何使用

1. 使用允許名單內的信箱取得驗證碼並登入。
2. 建立一趟旅程，填入日期範圍與描述。
3. 逐筆加入到訪地點與心得，或用「AI 幫我記」描述行程、核對草稿後批次加入。
4. 從時間軸回顧旅程，補充內容，或用搜尋與篩選找出足跡。
5. 到「回憶搜尋」輸入記得的線索，或開啟「AI 回憶助理」追問，點來源回到原紀錄。

若要公開提供服務，可依下方文件自行部署獨立站台，並透過信箱允許名單控制登入權限。

## 技術架構

- **後端：** Python 3.12、FastAPI。
- **前端：** Vue 3、TypeScript、Vite。
- **資料庫：** Neo4j Community，保存圖資料、對話與向量，使用內建 Vector Index。
- **檢索：** multilingual-e5-small、BM25、RRF 融合與查詢導向 NEXT。
- **AI：** OpenAI Responses API、結構化輸出與伺服器引用驗證；可選用 Configuration B 的文字回憶流程。
- **部署：** Docker Compose、Nginx、Cloudflare Tunnel。

E5 在自己的主機編碼；啟用 AI 對話時，必要的對話歷史與檢索證據會送至 OpenAI。
未設定 OpenAI Key 時仍可管理旅程與搜尋。

開發者可從[後端模組](backend/README.md)查找路由、檢索及對話的實作，從[研究工具](experiments/README.md)重現指定資料上的比較。產品驗收、環境需求與部署入口請見[測試](tests/README.md)及[部署](deploy/README.md)。

## 使用與部署

設定指令與操作細節集中於 `docs/`，依需求選擇入口：

| 我想要… | 文件 |
| --- | --- |
| 用繁中假資料試問功能、查看問題與預期依據 | [示範資料與功能試問](docs/getting-started/DEMO_GUIDE.md) |
| 在電腦上啟動專案、進行開發 | [本機開發與啟動](docs/getting-started/GETTING_STARTED.md) |
| 用 Gmail 寄送登入驗證碼 | [Google 帳戶與 Gmail SMTP 設定](docs/operations/GMAIL_SMTP.md) |
| 部署自己的公開網站 | [Cloudflare Tunnel 與 Docker 逐步教學](docs/deployment/CLOUDFLARE_TUNNEL.md) |
| 調整帳號、設定或排查錯誤 | [操作與排錯](docs/operations/OPERATIONS.md) |
| 使用搜尋、對話或重建向量索引 | [回憶搜尋與 AI 對話](docs/features/RECALL.md) |
| 使用足跡整理助手、手記篩選與手機介面 | [前端介面說明](docs/architecture/FRONTEND.md) |
| 瞭解安全分流、上下文壓縮與時區資料 | [後端處理流程](docs/architecture/BACKEND.md) |
| 備份、還原或回退版本 | [備份與還原](docs/operations/BACKUP_RESTORE.md) |
| 重現檢索比較實驗 | [評估說明](docs/research/EVALUATION.md) |
| 查閱系統架構與文件清單 | [文件索引](docs/README.md) |

## 研究基礎

本專案延伸自 [fuzzy-travel-recall-benchmark](https://github.com/LaimoKarca/fuzzy-travel-recall-benchmark)，
研究如何從不完整線索找回個人到訪事件，並比較 BM25、E5 向量檢索與圖結構輔助排序。

benchmark 專案提供實驗與可重現比較；TravelMemo 將此研究方向延伸成可使用的旅遊回憶管理系統。
公開檢索評估固定資料、文字表示、模型設定與參數。研究版 Configuration B 及採用多輪任務管理與確定性答案回復的產品版本各有自己的驗證範圍。
檢索評估方法論與重現步驟見[檢索評估說明](docs/research/EVALUATION.md)。

## 授權與私人資料

**原始碼公開，限非商用** · [TravelMemo 非商用授權條款 1.0](LICENSE)

| 允許 | 禁止 |
| --- | --- |
| 非商用的個人自架、教學、學術研究、公益服務 | 販售、收費代管、付費訂閱、廣告營利 |
| 非商用的重製、修改及再散布 | 整合至商業產品、用於營利業務或商業招攬 |

重製及分享請保留著作權聲明、授權全文與第三方聲明，散布修改版時請標明修改。上游程式和第三方依賴依各自授權使用。

**Source available for noncommercial use only.** Noncommercial copying, modification and redistribution are permitted under the [license](LICENSE).

`.env`、秘密備份、`docs/reference/`、私人資料、原始研究資料、模型權重、本機測試產物及根目錄的 `.vscode/` 不隨原始碼公開。
可公開重用的原創繁中示範手記、題庫與示意圖卡另放在 [examples/demo](examples/demo/)，用途見[示範指南](docs/getting-started/DEMO_GUIDE.md)。
自行部署時請使用自己的服務帳密；公開設定範例見 [.env.example](.env.example)。

### 影片與音樂

[下載完整版 MP4](https://raw.githubusercontent.com/LaimoKarca/TravelMemo/main/docs/media/travelmemo.mp4) · [繁體中文字幕](docs/media/travelmemo.zh-TW.srt)

影片以 Cedar 合成中文旁白，部分介面為展示而重排，草稿地名經人工校正。配樂〈Life of Riley〉由 [Kevin MacLeod](https://incompetech.com/) 創作，採 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) 授權，經節選、淡入淡出及混音。影片、預覽及其中的個人影像不適用程式碼的非商用授權。
