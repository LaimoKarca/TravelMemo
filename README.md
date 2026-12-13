<h1 align="center">TravelMemo</h1>

<p align="center">
  <a href="LICENSE"><img alt="Source available · Noncommercial" src="https://img.shields.io/badge/source%20available-noncommercial-985031"></a>
</p>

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

**想試用？** 作者的個人站採邀請制，歡迎來信 [laimo815109@gmail.com](mailto:laimo815109@gmail.com?subject=TravelMemo%20試用申請) 申請測試，請勿在公開 Issue 留下信箱。也可以先看[範例手記與試問](docs/getting-started/DEMO_GUIDE.md)，或[自行架設](docs/getting-started/GETTING_STARTED.md)。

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

### 從足跡到答案

```mermaid
flowchart LR
    A["樂成宮 · 第一次"] -->|NEXT| B["湯棧公益店"]
    B -->|NEXT| C["樂成宮 · 再訪"]
```

這是示意行程。兩次到訪同一地點，仍是兩筆不同的足跡。問「離開樂成宮後去哪？」時，先釐清是哪一次。NEXT 指向下一筆已記錄的足跡，途中可能還有沒記下的活動。

## 如何使用

1. 使用允許名單內的信箱取得驗證碼並登入。
2. 建立一趟旅程，填入日期範圍與描述。
3. 逐筆加入到訪地點與心得，或用「AI 幫我記」描述行程、核對草稿後批次加入。
4. 從時間軸回顧旅程，補充內容，或用搜尋與篩選找出足跡。
5. 到「回憶搜尋」輸入記得的線索，或開啟「AI 回憶助理」追問，點來源回到原紀錄。

若要公開提供服務，可依下方文件自行部署獨立站台，並透過信箱允許名單控制登入權限。

## 技術架構

```mermaid
flowchart LR
    U["Vue · 手機與桌面"] --> A
    subgraph Host["自架環境"]
        A["FastAPI · 工作階段與權限"] --> S["BM25 + E5 → RRF"]
        S <--> G["Neo4j · 足跡、NEXT、向量"]
        A --> V["引用與發布驗證"]
    end
    A -->|啟用對應 AI 功能時| M["OpenAI"]
    M -->|回答草稿| V
    V --> U
```

**執行產品**需要 `frontend/`、`backend/` 和部署設定。`experiments/` 與 `research/` 供研究重現，啟動網站不需要執行實驗。

- **後端：** Python 3.12、FastAPI。
- **前端：** Vue 3、TypeScript、Vite。
- **資料庫：** Neo4j Community，保存圖資料、對話與向量，使用內建 Vector Index。
- **檢索：** multilingual-e5-small、BM25、RRF 融合與查詢導向 NEXT。
- **AI：** OpenAI Responses API、結構化輸出與伺服器引用驗證；可選用 Configuration B 的文字回憶流程。
- **部署：** Docker Compose、Nginx、Cloudflare Tunnel。

**哪些資料會離開主機？** E5 在本機編碼。使用 OpenAI 功能時，依操作送出語音片段、照片、待整理的文字，或問題、必要對話歷史及檢索證據。登入郵件由站方設定的 SMTP 服務寄送。未設定 OpenAI 金鑰仍可管理手記與使用本機搜尋。

<details>
<summary>設計取捨與驗證方式</summary>

- **文字與語意互補。** BM25 找精確店名，E5 找相似描述。RRF 依名次合併，不必直接比較兩種分數的尺度。
- **同一份到訪紀錄。** Neo4j 同時保存向量、足跡與關係，讓來源引用與前後站能回到同一個事件版本。
- **權限由伺服器決定。** 登入資格與工作階段綁定，撤銷再邀請須重新驗證。引用會核對來源及版本，但有效引用仍不能保證模型每句話都正確。
- **如何驗證。** 使用合成手記與模型替身做回歸，另以隔離 Neo4j 測試帳號邊界與圖關係。詳見[測試指南](tests/README.md)。

</details>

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
以下為[繁中合成題庫原始評估](docs/research/EVALUATION.md#繁中題庫原始評估摘要)，涵蓋測試組 30 位虛構旅人的 2,400 道單一答案題。MRR@50 衡量正解在前 50 筆的排名，越高越好。

| 方法 | MRR@50 | 首筆命中 | 前五筆命中 |
| --- | ---: | ---: | ---: |
| BM25 | 0.586 | 50.0% | 68.9% |
| E5 | 0.624 | 53.8% | 73.2% |
| RRF | 0.651 | 57.5% | 74.8% |
| 查詢導向 NEXT | 0.761 | 69.7% | 82.8% |

在前後站題上，RRF 與查詢導向 NEXT 的 MRR@50 分別為 0.160 和 0.578。換成語意題，RRF 反而較高（0.890 對 0.806）。這些數字只衡量合成題的檢索排名，不能用來估計真實使用者的回答成功率。

研究版 Configuration B 及採用多輪任務管理與確定性答案回復的產品版本各有自己的驗證範圍。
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
