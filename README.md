# Discord 記帳 Bot

一個以自然語言操作的 Discord 機器人，支援記帳、待辦事項、提醒（含智慧匯報），以及一般聊天。

---

## 功能

| 功能 | 說明 | 範例 |
|------|------|------|
| **記帳** | 用自然語言描述消費，LLM 解析後請用戶確認，再寫入 MySQL | `我剛買咖啡花了 80 元` |
| **查詢記帳** | 查詢指定日期、日期區間、最近幾筆的消費明細 | `告訴我今天記帳的內容`、`查這個月的記帳` |
| **月報表** | 依類別統計指定月份的總支出 | `這個月花了多少`、`四月的支出統計` |
| **刪除 / 修改** | 刪除或修改已記錄的支出（需確認；確認後顯示最新記錄） | `刪掉剛才那筆`、`把金額改成 150` |
| **待辦事項** | 新增、查詢、修改、標記完成、刪除待辦（修改/完成/刪除需確認；確認後顯示最新清單） | `新增待辦：買牛奶`、`查我的待辦清單` |
| **提醒** | 設定、查詢、刪除提醒，支援重複提醒（刪除需確認；確認後顯示剩餘清單） | `明天早上九點提醒我開會`、`每天提醒我喝水` |
| **智慧匯報** | 提醒觸發時自動查詢資料並組成動態訊息，而非靜態文字 | `每天早上告訴我待辦清單`、`每月1號顯示本月支出` |
| **聊天** | 打招呼、詢問 Bot 功能，或一般閒聊 | `你好`、`你能做什麼` |
| **Web Dashboard** | 獨立 Flask 服務，網頁管理記帳與提醒 | `python dashboard.py` |

---

## 快速開始

### 1. 安裝依賴

```bash
conda create -n discord_env python=3.11
conda activate discord_env
pip install -r requirements.txt
```

### 2. 設定環境變數

```bash
cp .env.example .env
# 編輯 .env，填入以下設定
```

| 變數 | 預設值 | 說明 |
|------|--------|------|
| `DISCORD_TOKEN` | — | Discord Bot Token |
| `LLM_API_KEY` | — | LLM API 金鑰 |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | 支援任何 OpenAI-compatible API |
| `LLM_MODEL` | `gpt-4o-mini` | 模型名稱 |
| `DB_HOST` / `DB_USER` / `DB_PASSWORD` / `DB_NAME` | — | 記帳用 MySQL 連線資訊 |
| `REMINDER_DB_NAME` | — | 提醒 / 待辦用資料庫名稱（同帳號，不同 DB；自動建表） |
| `ALLOWED_CHANNEL_IDS` | 空（全部） | 限制回應頻道，逗號分隔 |
| `RESPOND_TO_DM` | `true` | 是否回應私訊 |
| `REQUIRE_MENTION` | `false` | 是否需要 @Bot 才回應 |
| `CONFIRMATION_TIMEOUT` | `60` | 等待確認的秒數 |
| `DASHBOARD_PORT` | `5000` | Web Dashboard 監聽埠 |

### 3. 啟動 Bot

```bash
conda run -n discord_env python bot.py
```

### 4. 停止 Bot

```bash
pkill -f "python.*bot.py"
```

> **注意**：重啟前務必先停止舊進程，否則多個進程同時運行會導致重複回覆。

### 5. Web Dashboard（選用）

```bash
# 與 bot.py 各自獨立，可同時執行
conda run -n discord_env python dashboard.py
# 開啟 http://localhost:5000
```

---

## 記帳功能說明

### 記錄支出（兩步驟確認）

1. 用自然語言告訴 Bot 你花了什麼錢
2. Bot 解析後列出品項、金額、日期，請你確認
3. 回覆「確認」寫入資料庫，回覆「取消」放棄

```
你：昨天吃拉麵花了 250
Bot：我幫你記這筆：
     📅 日期：2026-04-03
     🏷️ 品項：飲食
     💰 金額：$250
     確認記帳請回覆「確認」，不記帳請回覆「取消」

你：確認
Bot：✅ 記帳成功！（#42）
     📅 2026-04-03　🏷️ 飲食　💰 $250
```

### 查詢記帳記錄

```
你：告訴我今天記帳的內容
Bot：📋 2026-04-04 的記帳記錄

     `1.` 🏷️ 飲食　💰 $80　📝 早餐
     `2.` 🏷️ 交通　💰 $60

     ─────────────────
     💵 總金額：$140（共 2 筆）

你：查這個月的記帳
Bot：📋 2026-04-01 ～ 2026-04-04 的記帳記錄
     ...

你：最近 5 筆
Bot：📋 最近 5 筆記帳記錄
     ...
```

### 月報表

```
你：這個月花了多少
Bot：📊 2026-04 月報表

     🏷️ 飲食　💰 $2,100（8 筆）
     🏷️ 交通　💰 $480（4 筆）

     ─────────────────
     💵 本月總支出：$2,580
```

### 刪除 / 修改（兩步驟確認，確認後顯示最新記錄）

```
你：刪掉 #42 那筆
Bot：確認要刪除這筆記錄嗎？...
     確認請回覆「確認」，取消請回覆「取消」

你：確認
Bot：✅ 已刪除記帳記錄（#42）。

     📋 最近 10 筆記帳記錄
     ...（最新記錄列表）
```

---

## 待辦事項功能說明

重要性分三級：🔴 高、🟡 普通、🟢 低

```
你：新增待辦：準備簡報，重要性高
Bot：✅ 已新增待辦：🔴 **準備簡報**

你：查我的待辦清單
Bot：未完成待辦事項（共 3 項）

     1. 🔴 **準備簡報**（高）
     2. 🟡 **買牛奶**（普通）
     3. 🟢 **整理桌面**（低）

你：把準備簡報標記完成
Bot：確認要將 **準備簡報** 標記為完成嗎？
     確認請回覆「確認」，取消請回覆「取消」

你：確認
Bot：✅ 已標記為完成！

     未完成待辦事項（共 2 項）
     ...（最新清單）
```

---

## 提醒功能說明

### 設定提醒

支援單次、重複提醒，以及一次設定多個：

```
你：30 分鐘後提醒我去丟垃圾
Bot：⏰ 好的，我會在 14:30 提醒你：去丟垃圾

你：每天早上 9 點提醒我喝水
Bot：⏰ 好的，我會每天 09:00 提醒你：喝水

你：幫我設兩個提醒，一個 6 點吃藥，一個 9 點睡覺
Bot：⏰ 已設定 2 個提醒...
```

到時間後 Bot 會在原頻道發送 `⏰ <@用戶> 提醒：xxx`，失敗則改寄私訊。重複提醒附上 🔁 標籤。

### 智慧匯報提醒

提醒觸發時可自動查詢資料，而非只發靜態文字：

| action_type | 觸發時行為 |
|-------------|-----------|
| `todo_summary` | 自動列出未完成待辦清單 |
| `expense_yesterday` | 自動顯示昨天支出明細與總額 |
| `expense_today` | 自動顯示今天截至目前支出明細與總額 |
| `expense_monthly` | 自動顯示指定月份支出統計（依類別分組） |

```
你：每天早上9點告訴我待辦清單
Bot：⏰ 好的，我會每天 09:00 自動匯報你的待辦清單

你：提醒我查3月份的帳本
Bot：⏰ 好的，我會提醒你查看 2026-03 月份帳本報告
```

### 查詢 / 刪除提醒（刪除需確認，確認後顯示剩餘清單）

```
你：查看我的提醒清單
Bot：你目前的提醒事項...

你：刪掉喝水的提醒
Bot：確認要刪除這個提醒嗎？
     ⏰ 2026-04-05 09:00 - **喝水**
     確認請回覆「確認」，取消請回覆「取消」

你：確認
Bot：✅ 已刪除提醒。

     目前提醒清單：
     1. 2026-04-06 09:00 - 每日待辦提醒 [每天]
     ...
```

---

## Slash Commands

| 指令 | 說明 |
|------|------|
| `/expense <text>` | 記帳相關操作（新增/查詢/刪除/修改） |
| `/remind <text>` | 提醒相關操作（設定/查詢/刪除；刪除需在一般訊息回覆「確認」） |
| `/todo <text>` | 待辦事項操作（新增/查詢/修改/完成/刪除） |
| `/report [year_month]` | 月報表，留空為本月，格式 YYYY-MM |

Slash commands 啟動時自動同步至 Discord（全域同步，約需數分鐘至 1 小時生效）。

---

## 專案結構

```
discord_bot/
├── bot.py                    # 入口：Discord 事件處理、對話狀態流程、Slash Commands
├── dashboard.py              # Web Dashboard Flask 伺服器（獨立啟動）
├── config.py                 # 所有設定，從 .env 讀取
├── .env                      # 環境變數（不進版控）
├── .env.example              # 環境變數範本
├── requirements.txt
│
├── templates/
│   └── index.html            # Dashboard 前端（Tailwind CSS + 原生 JS，單頁應用）
│
├── core/
│   ├── conversation.py       # ConversationManager：追蹤每個 user 的 pending 確認狀態
│   ├── router.py             # ServiceRouter：LLM 分類 intent，派發給對應 Service
│   ├── action_registry.py    # ActionRegistry：智慧匯報動作登錄機制
│   └── reminder_manager.py   # ReminderManager：提醒的儲存（MySQL）、排程、重複提醒
│
├── services/
│   ├── base_service.py       # BaseService 抽象類別 + ServiceResult 資料結構
│   ├── llm_service.py        # LLMService：封裝 OpenAI-compatible API
│   ├── expense_service.py    # ExpenseService：記帳業務邏輯
│   ├── reminder_service.py   # ReminderService：提醒業務邏輯
│   ├── todo_service.py       # TodoService：待辦事項業務邏輯
│   └── chat_service.py       # ChatService：打招呼、問功能、一般聊天（default）
│
└── db/
    ├── expense_db.py         # MySQL CRUD（記帳）
    ├── reminder_db.py        # MySQL CRUD（提醒，自動建表）
    └── todo_db.py            # MySQL CRUD（待辦，自動建表）
```

---

## 已知限制

- `ConversationManager` 使用 in-memory dict，Bot 重啟後所有 pending 確認狀態消失
- 每次資料庫操作都建立新連線（無連線池），高流量時可改用 `mysql.connector.pooling`
- Slash commands 使用全域同步，每次重啟都會呼叫；若頻繁重啟可能觸發 Discord rate limit
- 每則訊息有兩次 LLM 呼叫：router 分類 + service 處理
- `expense_monthly` 智慧匯報的特定月份依賴 LLM 把 YYYY-MM 寫入 text 欄位；若 LLM 未正確寫入則 fallback 到當月
- `/remind` 刪除確認需用戶在一般訊息中回覆「確認」，無法直接在 slash interaction 中處理
