# Discord 記帳 Bot — 專案說明

## 專案用途

Discord 機器人，支援以下功能：
- **記帳**：用自然語言記錄、查詢、刪除、修改個人支出；支援月報表與最近幾筆查詢
- **提醒**：設定（含重複提醒）、查詢、刪除提醒事項，到點在 Discord 發送通知
- **聊天**：打招呼或詢問功能時介紹自己，其他話題作為一般聊天助手
- **Slash Commands**：`/expense`、`/remind`、`/report` 可直接輸入，無需自然語言路由

---

## 目錄結構

```
discord_bot/
├── bot.py                    # 入口：Discord 事件處理、對話狀態流程、Slash Commands
├── config.py                 # 所有設定，從 .env 讀取
├── .env                      # 環境變數（不進版控）
├── .env.example              # 環境變數範本
├── requirements.txt
│
├── core/
│   ├── conversation.py       # ConversationManager：追蹤每個 user 的 pending 確認狀態
│   ├── router.py             # ServiceRouter：LLM 分類 intent，派發給對應 Service
│   │                         #   - 根據各 service.description 動態組分類 prompt
│   │                         #   - LLM 呼叫失敗自動 retry 一次
│   └── reminder_manager.py   # ReminderManager：提醒的儲存（MySQL）、排程、重複提醒
│
├── services/
│   ├── base_service.py       # BaseService 抽象類別 + ServiceResult 資料結構
│   │                         #   - 新增 description 欄位供 router 動態組 prompt
│   ├── llm_service.py        # LLMService：封裝 OpenAI-compatible API
│   ├── expense_service.py    # ExpenseService：記帳業務邏輯（含月報表、刪除、修改）
│   ├── reminder_service.py   # ReminderService：提醒業務邏輯（含重複提醒）
│   └── chat_service.py       # ChatService：打招呼、問功能、一般聊天（default）
│
└── db/
    ├── expense_db.py         # MySQL CRUD（記帳：查詢、新增、刪除、修改、月報表、日期區間查詢）
    └── reminder_db.py        # MySQL CRUD（提醒：獨立 DB，自動建表）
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
  ├─ action="delete" → delete_expense()
  └─ action="edit"   → update_expense()
```

### 提醒流程

```
ReminderService.handle()
  ├─ 組 system prompt（現在時間、用戶提醒清單含重複標籤）
  ├─ 呼叫 LLMService.chat(json_mode=True)，失敗自動 retry
  └─ 解析 intent：
       set_reminder    → ReminderManager.add(recurrence) + schedule_new()
       list_reminders  → 格式化清單直接回覆
       delete_reminder → ReminderManager.delete()
       batch           → 逐一執行各 sub-action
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
        "service": "expense",
        "data": {
            "action": "record" | "delete" | "edit",
            # record: date, category, amount, note
            # delete: id
            # edit:   id, changes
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
created_at DATETIME DEFAULT CURRENT_TIMESTAMP
```

### Router 分類（`core/router.py`）

```json
{"service": "expense" | "reminder" | "chat"}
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

### ReminderService LLM 回傳格式

```json
// 設定提醒（含重複）
{"intent": "set_reminder", "data": {"text": "...", "remind_at": "YYYY-MM-DDTHH:MM:SS", "recurrence": "none|daily|weekly|monthly"}, "reply": "..."}

// 查詢清單
{"intent": "list_reminders", "data": null, "reply": "..."}

// 刪除
{"intent": "delete_reminder", "data": {"id": "a1b2c3d4"}, "reply": "..."}

// 批次操作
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

### 步驟 2：在 `bot.py` 的 `setup_services()` 註冊

```python
from services.your_service import YourService

def setup_services():
    llm = LLMService()
    router.set_llm(llm)
    router.register(ExpenseService(llm))
    router.register(ReminderService(llm, reminder_manager))
    router.register(YourService(llm))       # 新增
    router.register(ChatService(llm), default=True)
```

> **注意**：`description` 欄位會自動加入 router 的分類 prompt，不需要手動修改 `router.py`。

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
| `/remind <text>` | 提醒相關操作（設定/查詢/刪除） |
| `/report [year_month]` | 月報表，留空為本月，格式 YYYY-MM |

Slash commands 在 `bot.py` 中使用 `discord.app_commands.CommandTree` 定義。  
啟動時 `on_ready()` 自動呼叫 `tree.sync()` 同步到 Discord（全域同步，約需數分鐘至 1 小時生效）。

---

## 啟動與停止

```bash
# 啟動
conda run -n discord_env python bot.py

# 停止（確保只有一個進程）
pkill -f "python.*bot.py"

# 確認進程狀態
ps aux | grep "[b]ot.py"
```

> **注意**：重啟前務必先停止舊進程，否則多個進程同時運行會導致重複回覆。

---

## 已知限制

- `ConversationManager` 使用 in-memory dict，Bot 重啟後所有 pending 狀態消失
- 每次資料庫操作都建立新連線（無連線池），高流量時可改用 `mysql.connector.pooling`
- Slash commands 使用全域同步（`tree.sync()`），每次重啟都會呼叫；若頻繁重啟可能觸發 Discord rate limit
- 每則訊息有兩次 LLM 呼叫：router 分類 + service 處理
