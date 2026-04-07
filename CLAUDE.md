# Discord 記帳 Bot — 專案說明

## 專案用途

Discord 機器人，支援以下功能：
- **記帳**：用自然語言記錄、查詢、刪除、修改個人支出；支援月報表與最近幾筆查詢
- **提醒**：設定（含重複提醒）、查詢、刪除提醒事項，到點在 Discord 發送通知；支援智慧匯報（待辦清單/昨日消費/今日消費/月報表）
- **待辦事項**：新增、查詢、修改、標記完成、刪除待辦；支援重要性（低/普通/高）與備注
- **聊天**：打招呼或詢問功能時介紹自己，其他話題作為一般聊天助手
- **Slash Commands**：`/expense`、`/remind`、`/todo`、`/report` 可直接輸入，無需自然語言路由
- **Web Dashboard**：獨立 Flask 服務，提供記帳與提醒的網頁管理介面（`dashboard.py`）

---

## 目錄結構

```
discord_bot/
├── bot.py                    # 入口：Discord 事件處理、對話狀態流程、Slash Commands
├── dashboard.py              # Web Dashboard Flask 伺服器（獨立啟動，與 bot.py 無關）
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
│   │                         #   - 根據各 service.description 動態組分類 prompt
│   │                         #   - LLM 呼叫失敗自動 retry 一次
│   ├── action_registry.py    # ActionRegistry：智慧匯報動作登錄機制
│   │                         #   - 各 service 透過 get_reminder_actions() 自行登錄
│   │                         #   - ReminderManager 觸發時查 registry，不 hardcode service 邏輯
│   │                         #   - 動態產生 ReminderService system prompt 的 action_type 說明
│   │                         #   - execute() 傳入 context（含 reminder text），供 handler 讀取特定月份等資訊
│   └── reminder_manager.py   # ReminderManager：提醒的儲存（MySQL）、排程、重複提醒、智慧匯報
│                              #   - 觸發智慧匯報時將 reminder 資料打包為 context 傳給 ActionRegistry
│
├── services/
│   ├── base_service.py       # BaseService 抽象類別 + ServiceResult 資料結構
│   │                         #   - 新增 description 欄位供 router 動態組 prompt
│   ├── llm_service.py        # LLMService：封裝 OpenAI-compatible API
│   ├── expense_service.py    # ExpenseService：記帳業務邏輯（含月報表、刪除、修改）
│   │                         #   - 刪除/修改確認後自動顯示最近 10 筆記錄
│   ├── reminder_service.py   # ReminderService：提醒業務邏輯（含重複提醒、智慧匯報）
│   │                         #   - 刪除需二次確認（pending 流程），確認後顯示剩餘清單
│   │                         #   - batch 批次刪除直接執行，不走確認
│   │                         #   - confirm() 已實作（action="delete"）
│   ├── todo_service.py       # TodoService：待辦事項業務邏輯（新增/查詢/修改/完成/刪除）
│   │                         #   - 修改/完成/刪除確認後自動顯示最新未完成清單
│   └── chat_service.py       # ChatService：打招呼、問功能、一般聊天（default）
│
└── db/
    ├── expense_db.py         # MySQL CRUD（記帳：查詢、新增、刪除、修改、月報表、日期區間查詢）
    ├── reminder_db.py        # MySQL CRUD（提醒：獨立 DB，自動建表，支援 action_type）
    └── todo_db.py            # MySQL CRUD（待辦：同 reminder DB，自動建表）
```

> **注意**：`reminders.json` 已移除，提醒資料改存於 MySQL（`REMINDER_DB_NAME`）。

---

## 訊息處理流程

### 總覽

```
用戶說話 / 使用 Slash Command
  │
  ▼
bot.py on_message() / slash handler
  ├─ 過濾不該回應的訊息（bot 自己、錯誤頻道、未 @mention）
  ├─ 查 ConversationManager 是否有 pending
  │    └─ 有 pending：判斷「確認」或「取消」，跳到確認流程
  │
  ▼（無 pending，正常路徑）
ServiceRouter.route()
  ├─ 根據已註冊服務的 description 動態組 prompt，呼叫 LLM 分類
  │    expense  → ExpenseService
  │    reminder → ReminderService
  │    todo     → TodoService
  │    chat     → ChatService（default）
  └─ 呼叫對應 service.handle()
```

### 記帳流程

```
ExpenseService.handle()
  ├─ 組 system prompt（今日日期、類別、最近 10 筆記錄）
  ├─ 呼叫 LLMService.chat(json_mode=True)，失敗自動 retry
  └─ 解析 intent：
       record_expense  → ServiceResult(reply, pending={action:"record", ...})
       query_expense   → _query_by_date()，直接回覆
       query_monthly   → _query_monthly()，直接回覆
       query_recent    → _query_recent()，直接回覆
       query_date_range → _query_date_range()，直接回覆
       delete_expense  → ServiceResult(reply, pending={action:"delete", id})
       edit_expense    → ServiceResult(reply, pending={action:"edit", id, changes})
       unknown         → ServiceResult(reply)

  ▼（record / delete / edit 有 pending）
bot.py set_pending() → 等用戶說「確認」或「取消」

用戶說「確認」→ ExpenseService.confirm(pending_data)
  ├─ action="record" → insert_expense()
  ├─ action="delete" → delete_expense() + 顯示最近 10 筆記錄
  └─ action="edit"   → update_expense() + 顯示最近 10 筆記錄
```

### 提醒流程

```
ReminderService.handle()
  ├─ 組 system prompt（現在時間、用戶提醒清單含重複標籤）
  ├─ 呼叫 LLMService.chat(json_mode=True)，失敗自動 retry
  └─ 解析 intent：
       set_reminder    → ReminderManager.add(recurrence) + schedule_new()
       list_reminders  → 格式化清單直接回覆
       delete_reminder → ServiceResult(reply, pending={action:"delete", id})  ← 需二次確認
       batch           → 逐一執行各 sub-action（批次刪除直接執行，不走確認）

  ▼（delete_reminder 有 pending）
bot.py set_pending() → 等用戶說「確認」或「取消」

用戶說「確認」→ ReminderService.confirm(pending_data)
  └─ action="delete" → ReminderManager.delete() + 顯示剩餘提醒清單
```

### 提醒觸發（含重複提醒）

```
asyncio.Task 等待到指定時間
  ├─ 嘗試在原頻道發送 ⏰ 提醒訊息（重複提醒附上 🔁 標籤）
  ├─ 失敗則改 DM 用戶
  └─ 判斷 recurrence：
       "none"    → 從 DB 刪除
       "daily" / "weekly" / "monthly" → 計算下一次時間，更新 DB，重新排程
```

### Bot 重啟時

```
on_ready()
  ├─ reminder_db.ensure_table()（自動建立資料表，若不存在）
  ├─ ReminderManager.load()
  │    ├─ overdue（已過期）→ DM 通知用戶 + 從 DB 刪除
  │    └─ upcoming（未到期）→ 載入記憶體，重新排程 asyncio.Task
  ├─ tree.sync()（同步 slash commands）
  └─ 繼續正常服務
```

---

## 核心資料結構

### ServiceResult（`services/base_service.py`）

```python
ServiceResult(
    reply: str,           # 要傳給 Discord 的文字
    pending: dict | None  # 不為 None 時代表等待用戶確認
                          # 格式：{"service": "expense", "data": {...}}
)
```

### ConversationManager 內部格式（`core/conversation.py`）

```python
{
    user_id: {
        "service": "expense" | "todo" | "reminder",
        "data": {
            # expense:
            "action": "record" | "delete" | "edit",
            # record: date, category, amount, note
            # delete: id
            # edit:   id, changes

            # todo:
            "action": "edit" | "complete" | "delete",
            # edit:     id, changes
            # complete: id
            # delete:   id

            # reminder:
            "action": "delete",
            # delete: id
        },
        "expires_at": 1234567890.0
    }
}
```

### Reminder 資料格式（MySQL `reminders` 資料表）

```sql
id VARCHAR(8) PRIMARY KEY
user_id BIGINT
channel_id BIGINT
text VARCHAR(500)
remind_at DATETIME
recurrence ENUM('none', 'daily', 'weekly', 'monthly') DEFAULT 'none'
action_type VARCHAR(50) DEFAULT NULL   -- 智慧匯報類型（null = 一般文字提醒）
created_at DATETIME DEFAULT CURRENT_TIMESTAMP
```

**action_type 由 ActionRegistry 動態管理**，不在 reminder 層 hardcode。
目前已登錄的值（由各 service 的 `get_reminder_actions()` 提供）：
- `null` — 一般文字提醒（ReminderManager 直接發文字）
- `"todo_summary"` — TodoService 登錄：列出用戶未完成待辦清單
- `"expense_yesterday"` — ExpenseService 登錄：顯示昨天支出記錄與總額
- `"expense_today"` — ExpenseService 登錄：顯示今天支出記錄與總額
- `"expense_monthly"` — ExpenseService 登錄：顯示指定月份支出統計（依類別分組）；觸發時從 `text` 欄位解析 YYYY-MM，未指定則用當月

### Todo 資料格式（MySQL `todos` 資料表）

```sql
id VARCHAR(8) PRIMARY KEY
user_id BIGINT
name VARCHAR(500)
importance ENUM('low', 'normal', 'high') DEFAULT 'normal'
notes TEXT
status ENUM('pending', 'done') DEFAULT 'pending'
created_at DATETIME DEFAULT CURRENT_TIMESTAMP
updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
```

### Router 分類（`core/router.py`）

```json
{"service": "expense" | "reminder" | "todo" | "chat"}
```

分類 prompt 由各 service 的 `description` 欄位動態組成，新增 service 只需設定 `description`。

### ExpenseService LLM 回傳格式

```json
// 新增記帳
{"intent": "record_expense", "data": {"date": "YYYY-MM-DD", "category": "品項", "amount": 120, "note": ""}, "reply": "..."}

// 查詢日期
{"intent": "query_expense", "data": {"date": "YYYY-MM-DD"}, "reply": ""}

// 月報表
{"intent": "query_monthly", "data": {"year_month": "YYYY-MM"}, "reply": ""}

// 最近幾筆
{"intent": "query_recent", "data": {"limit": 10}, "reply": ""}

// 查詢日期區間（含「這個月」、「上個月」、「X 到 Y 日」等）
{"intent": "query_date_range", "data": {"start_date": "YYYY-MM-DD", "end_date": "YYYY-MM-DD"}, "reply": ""}

// 刪除（需確認）
{"intent": "delete_expense", "data": {"id": 5}, "reply": "確認訊息"}

// 修改（需確認）
{"intent": "edit_expense", "data": {"id": 5, "changes": {"amount": 150}}, "reply": "確認訊息"}

// 無法解析
{"intent": "unknown", "data": null, "reply": "友善的提示文字"}
```

### TodoService LLM 回傳格式

```json
// 新增待辦（直接執行）
{"intent": "add_todo", "data": {"name": "買牛奶", "importance": "normal", "notes": ""}, "reply": "✅ 已新增待辦：🟡 **買牛奶**"}

// 查詢清單
{"intent": "list_todos", "data": {"status": "pending"}, "reply": ""}

// 修改（需確認）
{"intent": "edit_todo", "data": {"id": "a1b2c3d4", "changes": {"importance": "high"}}, "reply": "確認訊息"}

// 標記完成（需確認）
{"intent": "complete_todo", "data": {"id": "a1b2c3d4"}, "reply": "確認訊息"}

// 刪除（需確認）
{"intent": "delete_todo", "data": {"id": "a1b2c3d4"}, "reply": "確認訊息"}

// 無法解析
{"intent": "unknown", "data": null, "reply": "友善說明"}
```

### ReminderService LLM 回傳格式

```json
// 設定提醒（含重複；action_type 為 null 時是一般提醒，非 null 時觸發自動匯報）
{"intent": "set_reminder", "data": {"text": "...", "remind_at": "YYYY-MM-DDTHH:MM:SS", "recurrence": "none|daily|weekly|monthly", "action_type": null}, "reply": "..."}

// 智慧匯報（每天早上9點列出待辦）
{"intent": "set_reminder", "data": {"text": "每日待辦提醒", "remind_at": "YYYY-MM-DDTHH:MM:SS", "recurrence": "daily", "action_type": "todo_summary"}, "reply": "..."}

// 特定月份帳本（text 必須含 YYYY-MM，讓 handler 知道查哪個月）
{"intent": "set_reminder", "data": {"text": "2026-03 月份帳本報告", "remind_at": "YYYY-MM-DDTHH:MM:SS", "recurrence": "none", "action_type": "expense_monthly"}, "reply": "..."}

// 查詢清單
{"intent": "list_reminders", "data": null, "reply": "..."}

// 刪除（需二次確認，reply 為確認訊息）
{"intent": "delete_reminder", "data": {"id": "a1b2c3d4"}, "reply": "確認要刪除這個提醒嗎？\n⏰ 2026-03-01 09:00 - **提醒內容**\n確認請回覆「確認」，取消請回覆「取消」"}

// 批次操作（批次刪除直接執行，不走確認）
{"intent": "batch", "actions": [...], "reply": "..."}
```

---

## 設定（`.env`）

| 變數 | 預設值 | 說明 |
|------|--------|------|
| `DISCORD_TOKEN` | — | Discord Bot Token |
| `LLM_API_KEY` | — | LLM API 金鑰 |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | 支援任何 OpenAI-compatible API |
| `LLM_MODEL` | `gpt-4o-mini` | 模型名稱 |
| `DB_HOST/USER/PASSWORD/NAME` | — | 記帳用 MySQL 連線資訊 |
| `REMINDER_DB_NAME` | — | 提醒用資料庫名稱（同帳號，不同 DB；自動建表） |
| `ALLOWED_CHANNEL_IDS` | 空（全部） | 限制回應頻道，逗號分隔 |
| `RESPOND_TO_DM` | `true` | 是否回應私訊 |
| `REQUIRE_MENTION` | `false` | 是否需要 @Bot 才回應 |
| `CONFIRMATION_TIMEOUT` | `60` | 等待確認的秒數 |
| `DASHBOARD_PORT` | `5000` | Web Dashboard 監聽埠（僅 dashboard.py 使用） |

---

## 如何新增一個 Service

### 步驟 1：建立 `services/your_service.py`

```python
from services.base_service import BaseService, ServiceResult

class YourService(BaseService):
    name = "your_service"
    description = "這個 service 負責的訊息類型描述（供 router 自動分類用）"
    intents = ["your_intent"]

    async def handle(self, user_id: int, content: str, context=None) -> ServiceResult:
        ...
        return ServiceResult(reply="回覆文字")

    async def confirm(self, user_id: int, pending_data: dict) -> ServiceResult:
        raise NotImplementedError
```

### 步驟 2：在 `bot.py` 的 `setup_services()` 建立並登錄

```python
from services.your_service import YourService

def setup_services():
    llm = LLMService()
    your_svc = YourService(llm)

    action_registry = ActionRegistry()
    for svc in [..., your_svc]:          # 加入 registry 掃描清單
        action_registry.register_from_service(svc)

    reminder_manager.set_action_registry(action_registry)

    router.set_llm(llm)
    router.register(...)
    router.register(ReminderService(llm, reminder_manager, action_registry))
    router.register(your_svc)            # 新增
    router.register(ChatService(llm), default=True)
```

> **注意**：`description` 欄位會自動加入 router 的分類 prompt，不需要手動修改 `router.py`。

### 步驟 3（選用）：若 service 需要提供智慧匯報，實作 `get_reminder_actions()`

```python
async def _action_my_summary(self, user_id: int, context: dict | None = None) -> str:
    # 查資料、組訊息主體，不含 ⏰ 前綴與提醒標題（由 ReminderManager 統一加）
    # context 包含 {"text": "reminder text", "reminder": {...}}
    # 可從 context["text"] 解析額外資訊，例如特定月份（YYYY-MM）
    return "訊息主體內容"

def get_reminder_actions(self) -> list[tuple[str, object, str]]:
    return [
        (
            "my_action_type",           # action_type 字串（存入 DB）
            self._action_my_summary,    # async handler(user_id, context) -> str
            "給 LLM 看的說明文字",       # 出現在 system prompt 的 action_type 清單
        ),
    ]
```

`ActionRegistry` 會自動：
- 讓 ReminderManager 知道這個 action_type 要怎麼執行
- 把說明文字加入 ReminderService 的 system prompt，讓 LLM 知道何時使用
- 觸發時將 `{"text": reminder["text"], "reminder": reminder}` 作為 context 傳入 handler

**特定月份的智慧匯報**：若 action_type 需要知道特定月份，LLM 應在 `text` 欄位中包含 `YYYY-MM`（例：`"2026-03 月份帳本報告"`），handler 再從 `context["text"]` 用 regex 解析。

---

## 如何新增資料庫操作

在 `db/expense_db.py` 或 `db/reminder_db.py` 新增函式，遵循現有模式：

```python
def your_new_query(...):
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute("SELECT ...", (params,))
        return cursor.fetchall()
    finally:
        cursor.close()
        conn.close()
```

`get_connection()` 已設定 `autocommit=True`，INSERT/UPDATE 不需要手動 commit。

---

## 如何修改 LLM 解析邏輯

各 service 的 system prompt 在對應檔案頂部的 `_SYSTEM_PROMPT` 字串：

| Service | 檔案 | 備註 |
|---------|------|------|
| ExpenseService | `services/expense_service.py` | 輸出必須是合法 JSON |
| ReminderService | `services/reminder_service.py` | 輸出必須是合法 JSON |
| ChatService | `services/chat_service.py` | 自由文字輸出 |
| Router 分類 | `core/router.py` | 由各 service.description 動態組成 |

---

## Slash Commands

| 指令 | 說明 |
|------|------|
| `/expense <text>` | 記帳相關操作（新增/查詢/刪除/修改） |
| `/remind <text>` | 提醒相關操作（設定/查詢/刪除/智慧匯報）；刪除需在一般訊息回覆「確認」 |
| `/todo <text>` | 待辦事項操作（新增/查詢/修改/完成/刪除） |
| `/report [year_month]` | 月報表，留空為本月，格式 YYYY-MM |

Slash commands 在 `bot.py` 中使用 `discord.app_commands.CommandTree` 定義。  
啟動時 `on_ready()` 自動呼叫 `tree.sync()` 同步到 Discord（全域同步，約需數分鐘至 1 小時生效）。

---

## 啟動與停止

```bash
# 啟動 Discord Bot
conda run -n discord_env python bot.py

# 停止（確保只有一個進程）
pkill -f "python.*bot.py"

# 確認進程狀態
ps aux | grep "[b]ot.py"
```

> **注意**：重啟前務必先停止舊進程，否則多個進程同時運行會導致重複回覆。

### Web Dashboard

```bash
# 啟動（與 bot.py 各自獨立，可同時執行）
conda run -n discord_env python dashboard.py
# 開啟 http://localhost:5000

# 自訂埠號
DASHBOARD_PORT=8080 conda run -n discord_env python dashboard.py
```

Dashboard 直接重用 `db/expense_db.py` 與 `db/reminder_db.py`，不需要另外設定資料庫。

### Dashboard REST API

| Method | 路徑 | 說明 |
|--------|------|------|
| GET | `/api/expenses?month=YYYY-MM` | 取得指定月份支出 |
| GET | `/api/expenses?start=YYYY-MM-DD&end=YYYY-MM-DD` | 取得日期區間支出 |
| GET | `/api/expenses?limit=N` | 取得最近 N 筆支出 |
| GET | `/api/expenses/summary?month=YYYY-MM` | 月份統計（依類別分組） |
| POST | `/api/expenses` | 新增支出（body: date, category, amount, note） |
| PUT | `/api/expenses/<id>` | 更新支出 |
| DELETE | `/api/expenses/<id>` | 刪除支出 |
| GET | `/api/categories` | 取得所有類別 |
| GET | `/api/reminders` | 取得所有提醒 |
| DELETE | `/api/reminders/<id>` | 刪除提醒 |

---

## 已知限制

- `ConversationManager` 使用 in-memory dict，Bot 重啟後所有 pending 狀態消失
- 每次資料庫操作都建立新連線（無連線池），高流量時可改用 `mysql.connector.pooling`
- Slash commands 使用全域同步（`tree.sync()`），每次重啟都會呼叫；若頻繁重啟可能觸發 Discord rate limit
- 每則訊息有兩次 LLM 呼叫：router 分類 + service 處理
- `expense_monthly` 智慧匯報的特定月份是靠 LLM 把 YYYY-MM 寫入 `text` 欄位，再由 handler 用 regex 解析；若 LLM 沒有正確寫入，則會 fallback 到當月
- `/remind` slash command 的刪除確認需用戶在一般訊息中回覆「確認」，無法直接在 interaction 中處理
