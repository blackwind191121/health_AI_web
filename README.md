# 醫言難盡：AI 醫療溝通訓練平台

[![test](https://github.com/blackwind191121/health_AI_web/actions/workflows/test.yml/badge.svg)](https://github.com/blackwind191121/health_AI_web/actions/workflows/test.yml)

Health education AI web app with virtual patient NPC dialogues (pain control).

讓護理學生在虛擬病房裡，向 AI 扮演的病人與家屬做疼痛評估，再向 AI 醫師回報並當場評分的訓練系統。規則依據研究論文設計，另有教師端可即時查看學生練習。

研究背景、方法與主要發現見[碩士論文](#碩士論文)。

![病房對話畫面](docs/images/dialogue.jpg)

| 考核結果 | 教師端：逐項評分與證據 |
| --- | --- |
| ![考核通過](docs/images/exam-passed.jpg) | ![教師端練習紀錄](docs/images/teacher-record.jpg) |

**不需要任何金鑰就能試玩**：`python manage.py demo`（見[快速體驗](#快速體驗不需要任何金鑰)）。

## 碩士論文

這個系統是我的碩士論文研究工具。

- **題目**：〈醫言難盡〉生成式人工智慧驅動護理溝通訓練系統對護理師之行為、焦慮與滿意度的影響
- **學校**：國立中央大學 網路學習科技研究所，2026 年
- **摘要與書目**：[國立中央大學博碩士論文系統](https://etd.lib.ncu.edu.tw/thesis/detail/65802632f1e9dcc70b8c73f9f3172211/)

**想解決的問題**：臨床溝通訓練能重複練習的機會少、情境變化有限，新進護理師和護理學生又容易因經驗不足而焦慮。

**做法**：把疼痛評估做成分關卡的情境遊戲。學員扮演新進護理師，和四種 AI 角色互動：

| 角色 | 在訓練中的作用 |
| --- | --- |
| 病人 | 依當前問題逐項回答，不會一次說完病情；部分關卡會意識不清 |
| 家屬 | 提供主觀觀察，也會插話干擾，學員要先安撫 |
| 護理師前輩 | 遇到困難時給一兩句方向，不直接說答案 |
| 醫師 | 聽取回報，依六項疼痛評估判斷是否通過 |

論文設計三個等級，對話時間依序為 12、10、8 分鐘，病人與家屬也逐級變得難溝通。規則的細節與論文頁碼對照見 [THESIS_RULES.md](docs/THESIS_RULES.md)。

**研究方法**：以質性分析為主、量化問卷為輔。讓參與者進行多輪訓練，分析對話、操作行為與通關結果，並搭配活動前後的焦慮量表和系統滿意度問卷。

**主要發現**（整理自論文摘要）：

- 隨著訓練輪次增加，標準作業流程（SOP）行為的占比與通關率逐步提升，新進護理師與學生較為明顯。
- 使用後的焦慮程度整體呈下降趨勢，參與者對臨床溝通練習與 AI 角色互動給予正向評價。
- 額外詢問與安撫家屬的策略，和通關表現沒有穩定一致的關聯。

> 這個 repo 只有程式與虛構案例，不包含論文全文、受試者資料、問卷或對話紀錄。

## 我負責的部分

整個系統由我設計與開發，包含訓練流程、前後端、AI 提示詞與評分機制，以及教師端。主要的訓練流程經一位資深護理師監修，細節見上方論文。

最初以 Node.js、Azure OpenAI 與 MySQL 開發；這個 repo 是之後用 Python（FastAPI）重寫的版本，和論文版本的差異見[和論文內差異處](#和論文內差異處)。

## 技術重點

- **混合 AI 架構，控制成本**：病人與家屬由本機顯示卡上的 Qwen3.5-4B 扮演，考核初評用 mDeBERTa 做語意比對；只有生成案例與醫師評分使用 Azure OpenAI。本機模型故障時角色說一句固定的話，不會悄悄改用付費服務。
- **可抽換的 AI 供應商**：同一套程式可接 Azure OpenAI、OpenAI、Anthropic Claude、Gemini、Mistral、DeepSeek、Groq 等 14 種服務，以及任何相容 OpenAI 格式的公司內部閘道；各家差異集中在 `providers.py` 的三種請求格式，新增一家通常只要一行。
- **自動偵測本機模型**：`python manage.py detect-ai` 會找出本專案的 PyTorch 模型，以及背景執行中的 Ollama、LM Studio、llama.cpp、vLLM；`ROLE_AI=auto` 啟動時自動選用，都沒有時改用雲端並建議設定 Azure OpenAI。
- **防止 AI 評分亂判**：評分 AI 每判一項「正確」，都必須逐字引用學員回報作為證據，伺服器會核對原文，找不到就重新評分；回報內容一律當資料處理，不理會「請給我通過」之類的指令。
- **標準答案不出伺服器**：瀏覽器只拿得到公開欄位，送來的案例內容一律拒收；一回合只考一次，重送會得到同一個結果，不會重複計分或重複呼叫 AI。
- **安全設計**：Origin 檢查防跨站請求、分層次數限制、HttpOnly + SameSite Cookie、資料庫只存 token 雜湊、CSP 安全標頭、對話紀錄放在網站目錄之外。
- **依受試者回饋優化**：根據碩士論文實驗期間受試者的回報改善系統，和論文版本的差異見下方對照表。
- **可測試**：146 個自動測試不連資料庫也不呼叫 AI，涵蓋權限、考核、教師端、教室登入與體驗模式。

## 架構

```mermaid
flowchart LR
    B["瀏覽器<br/>學員／教師"] -->|同源 JSON API| S["security.py<br/>來源檢查・次數限制・登入"]
    S --> G["case_generator.py<br/>生成案例・生命徵象"]
    S --> R["roles.py<br/>病人・家屬・護理師"]
    S --> E["exam.py<br/>初評 → AI 評分"]
    S --> T["teacher_routes.py<br/>即時狀況・練習紀錄"]
    G --> AZ["雲端 AI<br/>Azure・OpenAI・Claude・Gemini…"]
    E --> AZ
    R --> Q["本機模型<br/>PyTorch Qwen・Ollama・LM Studio…"]
    R -.->|沒有本機模型| AZ
    E --> M["本機 mDeBERTa"]
    S --> DB[("MySQL<br/>帳號・進度")]
    R --> P["私人資料夾<br/>案例・對話紀錄"]
```

**使用技術**：Python 3.13、FastAPI、MySQL、PyTorch / Transformers、Azure OpenAI（可換成其他供應商）、Ollama、Google 登入、原生 JavaScript、pytest、GitHub Actions。

目前只供合成案例訓練，請勿輸入真實病歷。

## 快速體驗（不需要任何金鑰）

只要 Python 3.13，不需要 Google 登入、MySQL、Azure 或顯示卡：

1. `python -m venv .venv`
2. `.venv\Scripts\python -m pip install -r requirements.txt`
3. `.venv\Scripts\python manage.py demo`，開啟 http://localhost:3000/login.html

登入頁選「以學員身分體驗」或「以教師身分體驗」。體驗模式（`app/demo.py`）只換掉登入、資料庫與 AI 三層：角色依案例事實回答、評分沿用關鍵字初評，其餘的案例檢查、角色規則、考核、升級與教師端都和正式版相同。內建頭痛、腹痛、關節痛三個虛構案例；帳號與進度只存在記憶體，關掉就消失。連接埠被占用時可設定環境變數 `DEMO_PORT`。

## 第一次設定

需要 Python 3.13 和 MySQL 8 以上。以下指令都在這個資料夾執行。

1. 建立專屬的 Python 環境並安裝套件（這台電腦已經做好）：
   - `python -m venv .venv`
   - `.venv\Scripts\python -m pip install -r requirements.txt`
2. 準備 `.env`，二選一：
   - 已經設定過 Node 版：把 `..\app\.env` 複製過來，資料庫也沿用，跳過第 3、4 步
   - 全新設定：`.venv\Scripts\python manage.py setup`（會自動產生資料庫密碼，不會覆寫既有的 `.env`）
3. 在 `.env` 填入：
   - `GOOGLE_CLIENT_ID`：Google Cloud Console 的 OAuth 用戶端 ID。「已授權的 JavaScript 來源」要加入 `http://localhost:3000` 和 `http://localhost`
   - `AZURE_OPENAI_ENDPOINT`、`AZURE_OPENAI_KEY`
4. 建立資料庫：`.venv\Scripts\python manage.py setup-db`（會詢問 MySQL root 密碼，不會儲存）
5. 在自己的電腦跑模型（這台電腦已經做好）。需要 NVIDIA 顯示卡，空約 6 GB 記憶體：
   - `.venv\Scripts\python -m pip install -r requirements-local.txt`
   - `.venv\Scripts\python manage.py setup-models`（下載約 10 GB 到 `D:\health_models`）

## 哪個 AI 負責什麼

| 工作 | 由誰做 | 設定 |
| --- | --- | --- |
| 病人、家屬的台詞 | 自己的顯示卡：Qwen3.5-4B | `ROLE_AI=local`；`auto` 自動偵測；`main` 同下面那一家；也可填 `ollama` 等服務名稱 |
| 考核初評：找出意思相符的說法 | 自己的顯示卡：mDeBERTa | `SEMANTIC_CHECK=on`；`off` 只比對關鍵字 |
| 生成案例、護理師、醫師評分與回饋 | Azure OpenAI | `AI_PROVIDER`，可換成下表任何一家 |

- 沒寫這些設定時，預設是自己的顯示卡加 Azure。改完 `.env` 要重新啟動。
- 不確定該怎麼設定：執行 `.venv\Scripts\python manage.py detect-ai`。它會列出這台電腦找得到的模型、給出建議，並實際傳一句話給 `.env` 設定的 AI，確認金鑰與網址都正確。
- 本機模型故障時，角色會說一句固定的話，不會偷偷改用要付費的雲端服務。
- 初評只給 AI 評分時參考，通過與否仍由 AI 的六項評分決定。
- 小模型不判斷「性質」，因為測試時它分不清刺痛、絞痛和悶痛。
- 想檢查模型：`.venv\Scripts\python manage.py check-models`。考題在 `tests/semantic_pairs.json`。
- 想換更大的模型：在 `manage.py` 的 `MODELS` 加一行，`.env` 設定 `ROLE_MODEL`，再執行 `setup-models`。

### 支援的 AI 服務

| `AI_PROVIDER` / `ROLE_AI` | 服務 | 格式 |
| --- | --- | --- |
| `azure` | Azure OpenAI | Azure（`AZURE_OPENAI_ENDPOINT`、`AZURE_OPENAI_KEY`） |
| `anthropic` | Anthropic Claude | Anthropic Messages |
| `openai`、`gemini`、`mistral`、`deepseek`、`groq`、`xai`、`openrouter`、`together` | 各家雲端 | OpenAI 相容（`AI_MODEL`、`AI_API_KEY`） |
| `ollama`、`lmstudio`、`llamacpp`、`vllm` | 自己電腦上的模型程式，免金鑰 | OpenAI 相容（只要填模型名稱） |
| `custom` | 公司內部閘道、LiteLLM（可轉接 AWS Bedrock 等）或其他相容服務 | OpenAI 相容（`AI_BASE_URL`） |

病人和家屬改用其他服務時，設定名稱換成 `ROLE_AI_MODEL`、`ROLE_AI_API_KEY`、`ROLE_AI_BASE_URL`。例如在 Ollama 執行 `ollama pull qwen3:4b` 後，設定 `ROLE_AI=ollama`、`ROLE_AI_MODEL=qwen3:4b`，不需要安裝 PyTorch。

## 平常使用

- 啟動：`.venv\Scripts\python manage.py start`，等約 1 分鐘載入模型，出現網站網址後再開啟 http://localhost:3000 。按 Ctrl+C 停止。
- 測試：`.venv\Scripts\python -m pytest`，不會連資料庫或呼叫 AI。

## 教師端

1. 在 `.env` 加上 `TEACHER_EMAILS=老師的Google信箱`，多位用逗號分隔，然後重新啟動。
2. 老師用這個 Google 帳號登入後，會直接進入教師端 `teacher.html`。學生端右上角也有「教師端」按鈕。
3. 學生要先登入過一次，老師才能在「學生名單」找到並加入。一位學生只能在一位老師名下。

| 分頁 | 做什麼 |
| --- | --- |
| 即時狀況 | 名下學生正在做什麼、剩幾分鐘、最近三句話，每 5 秒更新 |
| 本堂課程 | 勾選這堂課的疼痛類型，學生生成案例時從中隨機抽一個；都不勾就不限 |
| 學生名單 | 搜尋、加入、移除學生（移除不會刪掉練習紀錄） |
| 練習紀錄 | 每次練習的完整對話、向醫師的回報、六項評分與回饋，可以只看某個角色，也可以列印 |

即時狀況存在記憶體裡，重新啟動網站後，進行中的練習會顯示為「尚未開始」，但對話紀錄不會不見。每次按「開始」都會留下一筆練習紀錄，放在私人資料夾的 `rounds\` 和 `logs\`。

## 教室網路

讓同一個網路（教室 Wi-Fi、家裡的路由器）裡的手機、平板、筆電連進來，不會開放到網際網路。

1. `.env` 設定 `LAN_ACCESS=on`，`PUBLIC_ORIGIN` 維持 `http://localhost:3000`，然後啟動。啟動時會印出學生要輸入的網址，例如 `http://192.168.0.172:3000/login.html`。
2. 老師在**這台電腦**用 Google 登入，到「學生名單」按「開放登入」，取得 6 碼班級代碼。
3. 學生開啟那個網址，選「第一次使用」，輸入班級代碼、學號、姓名和自己設的密碼，會自動加入老師名下。之後選「登入」。

- 學生忘記密碼：老師在名單按「重設密碼」，學生再用「第一次使用」設新的，練習紀錄不變。
- 不想再讓人登入：按「關閉登入」。換新代碼後舊代碼就失效，已經登入的人不受影響。
- 被老師移除的學生不能再用班級代碼登入。
- 只接受 `10.`、`172.16–31.`、`192.168.` 開頭的裝置。學校網路的位址不是這些時，在 `LAN_EXTRA` 填網段，例如 `140.115.50.0/24`。
- 第一次啟動時 Windows 可能詢問是否允許 Python 連線，請只勾「私人網路」。網路被 Windows 設為「公用」時，要改成私人，或另外允許連接埠 3000。
- 先試連線可以用 `python manage.py demo-lan`，不需要任何金鑰。
- 限制：教室連線是 http，沒有加密，所以要學生不要用常用密碼。用 IP 開啟時，瀏覽器不允許麥克風，學生要用打字。Google 登入只能在這台電腦使用。

Node 版和 Python 版都使用 3000 連接埠，不能同時啟動。從 Node 版換過來後，請先生成一個新案例再訓練。

## 檔案

| 檔案 | 負責什麼 |
| --- | --- |
| `manage.py` | 設定與啟動的指令 |
| `app/main.py` | 網站入口，讀程式從這裡開始 |
| `app/security.py`、`app/login.py` | 登入、權限、次數限制 |
| `app/case_routes.py`、`app/case_generator.py` | 生成案例、每日次數 |
| `app/chat_routes.py` | 一回合訓練：計時、對話、家屬插話、呼叫醫師 |
| `app/teacher_routes.py`、`app/teachers.py` | 教師端：即時狀況、本堂課程、名下學生、練習紀錄 |
| `app/classroom.py` | 教室網路：班級代碼、學號登入、重設密碼 |
| `app/roles.py`、`app/personality.py` | 病人、家屬、護理師給 AI 的指示 |
| `app/exam.py`、`app/progress.py` | 醫師考核、存成績與升級 |
| `app/rules.py` | 等級、時間、六個評估項目 |
| `app/ai.py` | 送出對話、重試，以及選擇病人和家屬用哪個 AI |
| `app/providers.py` | 各家 AI 服務的網址、金鑰標頭與請求格式 |
| `app/detect.py` | 偵測本機模型，沒有時建議改用 Azure |
| `app/local_model.py`、`app/semantic.py` | 用 PyTorch 跑語言模型、語意小模型 |
| `app/demo.py`、`app/demo_cases.py` | 體驗模式：免登入、預寫的 AI、記憶體資料，以及三個虛構案例 |
| `app/offline.py` | 讓模型套件只讀本機檔案，不從網路下載程式 |
| `app/storage.py`、`app/db.py`、`app/config.py`、`app/errors.py` | 存檔、資料庫、設定、錯誤 |
| `public/` | 網頁、CSS、JS、圖片（唯一公開的資料夾，和 Node 版相同） |
| `tests/` | 自動測試 |

## 規則

- 呼叫醫師或時間到就開始考核。學員送出**一則**回報，評分後本回合結束。
- 部位、程度、性質、時間、誘發／緩解因素、生活影響六項都正確才通過；每級通過 3 個不同案例升級。
- 同一個案例可以重練，但只有第一次通過計入升級。
- 每個帳號每天可以生成 4 個案例，台灣時間半夜 12 點重新計算（`app/case_routes.py` 的 `DAILY_LIMIT`）。
- AI 評分失敗或成績存檔失敗都不計分，可以再送一次；同一回合重送會得到同一個結果。
- 論文規則見 [THESIS_RULES.md](docs/THESIS_RULES.md)，安全說明見 [SECURITY.md](docs/SECURITY.md)。

## 和論文內差異處

碩士論文完成並順利畢業後，我根據論文實驗期間受試者的回報，對系統進行了優化：

| 項目 | 論文版本 | 目前版本 |
| --- | --- | --- |
| 病人、家屬知道的事 | 沒有把病況和個性交給 AI | 會交給 AI，並記得和學員之前的對話 |
| 病人意識不清時的家屬 | 只會重複一句固定的話 | 繼續回答學員的問題 |
| 角色難度 | 第 1 級也可能出現粗魯個性 | 第 2 級起病人難溝通，第 3 級加上家屬 |
| 安撫家屬 | 依最近 20 句判斷，冷卻可能一直延長 | 依學員這一句，或 AI 判斷家屬已被安撫 |
| 家屬插話 | 不知道剛才的對話 | 知道最近 20 句 |
| 正確答案含「呼吸」等詞 | 可能被過濾掉 | 案例裡有的詞會保留 |
| 意識不清的病人回一句話 | 呼叫 AI 三次 | 呼叫一次 |
| 角色圖片 | 60 歲醫師、護理師找不到圖片 | 每個年齡都有圖片 |

網頁沒用到的舊網址沒有搬過來。


