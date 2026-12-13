# 登入與健康檢查 API

[文件索引](../README.md)

所有介面位於 `/api/v1`。登入狀態查詢與登出使用同網域 Cookie 工作階段。應用錯誤及請求格式驗證錯誤回傳 `{ "detail": "錯誤說明" }`。

| 方法與路徑 | 請求與回應 |
| --- | --- |
| POST `/auth/request-code` | `{email}`，回傳 202 `{message,retry_after}`；格式正確且未超限時統一受理，符合資格才在回應後寄信。202 不保證送達，過於頻繁 429 |
| POST `/auth/verify-code` | `{email,code}`，成功回傳 `{user:{id,email,is_admin},csrf_token}` 並設定 HttpOnly Cookie；驗證碼無效或過期 401 |
| GET `/auth/me` | 回傳 `{user:{id,email,is_admin},csrf_token}`；未登入 401 |
| POST `/auth/logout` | 需 `X-CSRF-Token`，回傳 204 並撤銷工作階段 |
| GET `/admin/members` | 僅限管理員，回傳 `{items:[{email,source,invited_at}]}`。`source` 為 `configured` 或 `invited`，`invited_at` 為 Unix 秒數或 `null` |
| POST `/admin/members` | 僅限管理員，需 `X-CSRF-Token`。以 `{email}` 新增登入資格，回傳 200 與更新後名單。重複新增保留原授權 |
| DELETE `/admin/members` | 僅限管理員，需 `X-CSRF-Token`。以 `{email}` 撤銷管理員授予的資格，回傳 200 與更新後名單。撤銷不存在的邀請仍回傳 200。伺服器設定中的信箱回傳 409 |
| GET `/health/live` | 存活狀態 `{status:"ok"}` |
| GET `/health/ready` | 回傳 `{status,database,smtp_configured}`。能連接資料庫且已設定 SMTP 主機時回傳 200，否則 503。此端點不寄信。 |

正式環境啟用 Secure、HttpOnly、SameSite Cookie；CSRF token 保存在前端記憶體。
`ADMIN_EMAIL` 選填，啟用時必須屬於伺服器的 `ALLOWED_EMAILS`。未登入讀取管理端點回傳 401，非管理員或寫入缺少有效 CSRF token 回傳 403。
新增邀請只開放該信箱索取登入驗證碼。首次成功驗證才建立帳號。撤銷後既有驗證碼及工作階段失效，保留原有資料。重新邀請需再次驗證。
允許名單、驗證碼期限及 SMTP 設定見 [操作文件](../operations/OPERATIONS.md)。
