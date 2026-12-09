# 安全說明（Python 版）

目前只供本機、合成案例使用，還沒有達到醫院病歷系統的上線條件。

## 已實作

| 項目 | 做法 | 程式 |
| --- | --- | --- |
| 登入 | Google 官方套件驗證憑證，用 Google 的帳號編號綁定，不相信瀏覽器傳來的 email | `login.py` |
| 登入狀態 | 隨機 token 放在 HttpOnly、SameSite=Strict cookie；資料庫只存雜湊；8 小時到期；重新登入會取代舊的登入 | `login.py`、`security.py` |
| 只能看自己的資料 | 使用者編號一律取自登入狀態；請求附上的編號、email 或練習鍵不符就拒絕 | `security.py` |
| 管理員 | 只有 `ADMIN_GOOGLE_SUBS` 列出的 Google 帳號能改疼痛主題 | `case_routes.py` |
| 防止別的網站冒用 | 寫入請求必須來自 `PUBLIC_ORIGIN`，而且是 JSON | `security.py` |
| 標準答案 | 只存在伺服器，回傳案例時只挑明確列出的欄位；不接受瀏覽器上傳答案 | `case_routes.py` |
| 考核 | 成績只由伺服器決定；學員文字以資料形式交給評分 AI；寫回饋的 AI 拿不到答案 | `exam.py` |
| 次數限制 | 每 IP 每分鐘 120 次、登入 15 分鐘 20 次、對話每帳號每分鐘 20 次、每天生成 4 次（失敗也計次） | `security.py`、`case_routes.py` |
| 大小限制 | 請求最大 32 KB，訊息最多 2,000 字 | `security.py` |
| 公開檔案 | 只公開列出的網頁與 `public/` 內的資源資料夾 | `main.py` |
| 日誌 | 只記時間、分類、錯誤種類與代碼，不記對話、金鑰或網址 | `errors.py` |
| 本機模型 | 固定版本，只讀本機檔案；關閉模型套件自動下載並執行程式的功能 | `offline.py`、`manage.py` |
| 私人資料 | 案例與對話存在專案外的 `PRIVATE_DATA_DIR` | `storage.py` |
| 資料庫 | 網站使用專用帳號，不用 root；SQL 的值一律用 `%s` 佔位；連到其他主機時強制加密 | `db.py`、`manage.py` |

既有帳號如果沒有 Google 綁定紀錄，登入會得到 409，要由管理員確認本人後建立 `auth_identities` 對應。

## 對外開放前必須完成

- `PUBLIC_ORIGIN` 改成 HTTPS 網址，網站仍只監聽本機，由通道程式轉入。
- 次數限制依 IP 計算，只相信本機通道提供的 `X-Forwarded-For`。通道在另一台電腦時，要修改 `manage.py` 的 `forwarded_allow_ips`。
- 訂出 AI 費用的總上限，以及誰可以登入。目前只有每個帳號的限制，任何 Google 帳號都能登入。
- 檢查舊專案的金鑰與密碼檔是否曾經外流；曾外流就要到 Google、Azure 重新產生。
- 設定 `PRIVATE_DATA_DIR` 的 Windows 資料夾權限、磁碟加密與備份。
- 用兩個真實帳號驗證登入、登出，以及互相看不到資料。

## 還沒有解決

- 次數限制與回合狀態存在記憶體，只能執行一個伺服器程序。
- 病人是否意識不清，仍由瀏覽器依等級計時後通知伺服器。
- 病人和家屬的 AI 知道病況，學員可能用話術一次套出答案。
- 網頁仍有寫在 HTML 裡的程式，所以 CSP 保留 `unsafe-inline`。
- 對話與成績沒有保留期限，也沒有自動清理。
