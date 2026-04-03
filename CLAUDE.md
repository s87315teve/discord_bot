# Discord 記帳 Bot — 專案說明

## 專案用途

Discord 機器人，支援以下功能：
- **記帳**：用自然語言記錄個人支出，LLM 解析後確認寫入 MySQL；支援查詢指定日期的記帳記錄
- **提醒**：設定、查詢、刪除提醒事項，到點在 Discord 發送通知
- **聊天**：打招呼或詢問功能時介紹自己，其他話題作為一般聊天助手

---

## 目錄結構

```
discord_bot/
├── bot.py                    # 入口：Discord 事件處理、對話狀態流程
├── config.py                 # 所有設定，從 .env 讀取
├── reminders.json            # 提醒事項持久化（自動產生，不進版控）
├── .env                      # 環境變數（不進版控）
├── .env.example              # 環境變數範本
├── requirements.txt
│
├── core/
│   ├── conversation.py       # ConversationManager：追蹤每個 user 的 pending 確認狀態
│   ├── router.py             # ServiceRouter：LLM 分類 intent，派發給對應 Service
│   └── reminder_manager.py   # ReminderManager：提醒的儲存、排程、持久化
│
├── services/
│   ├── base_service.py       # BaseService 抽象類別 + ServiceResult 資料結構
│   ├── llm_service.py        # LLMService：封裝 OpenAI-compatible API
│   ├── expense_service.py    # ExpenseService：記帳業務邏輯
│   ├── reminder_service.py   # ReminderService：提醒業務邏輯
│   └── chat_service.py       # ChatService：打招呼、問功能、一般聊天（default）
│
└── db/
    └── expense_db.py         # MySQL CRUD（get_categories / insert_expense）
```

---

## 訊息處理流程

### 總覽

```
用戶說話
  │
  ▼
bot.py on_message()
  ├─ 過濾不該回應的訊息（bot 自己、錯誤頻道、未 @mention）
  ├─ 查 ConversationManager 是否有 pending
  │    └─ 有 pending：判斷「確認」或「取消」，跳到確認流程
  │
  ▼（無 pending，正常路徑）
ServiceRouter.route()
  ├─ 呼叫 LLM 分類訊息屬於哪個 service
  │    expense  → ExpenseService
  │    reminder → ReminderService
  │    chat     → ChatService（default）
  └─ 呼叫對應 service.handle()
```

### 記帳流程（兩步驟）

```
ExpenseService.handle()
  ├─ 組 system prompt（含今日日期、DB 中現有類別）
  ├─ 呼叫 LLMService.chat(json_mode=True)
  └─ 解析 LLM 回傳的 JSON：
       intent = "record_expense" → 回傳 ServiceResult(reply, pending={service, data})
       intent = "query_expense"  → 呼叫 _query_by_date()，直接回傳格式化清單
       intent = "unknown"        → 回傳 ServiceResult(reply)（無 pending）

  ▼（若有 pending，record_expense 才有）
bot.py set_pending() → 等用戶說「確認」或「取消」

用戶說「確認」
  ▼
ExpenseService.confirm(pending_data)
  ├─ 呼叫 insert_expense()
  └─ 回傳成功訊息
```

### 查詢記帳流程（直接回覆，無確認步驟）

```
ExpenseService._query_by_date(date)
  ├─ 呼叫 get_expenses_by_date(date)
  ├─ 無記錄 → 回傳「沒有記帳記錄」提示
  └─ 有記錄 → 格式化逐筆清單 + 總金額，直接回覆
```

### 提醒流程（直接執行，無確認步驟）

```
ReminderService.handle()
  ├─ 組 system prompt（含現在時間、用戶現有提醒清單）
  ├─ 呼叫 LLMService.chat(json_mode=True)
  └─ 解析 intent：
       set_reminder    → ReminderManager.add() + schedule_new()
       list_reminders  → 格式化清單直接回覆
       delete_reminder → ReminderManager.delete()
```

### 提醒觸發

```
asyncio.Task 等待到指定時間
  ├─ 嘗試在原頻道發送 ⏰ 提醒訊息
  ├─ 失敗則改 DM 用戶
  └─ 從 reminders.json 刪除該筆記錄
```

### Bot 重啟時

```
on_ready()
  ├─ ReminderManager.load()
  │    ├─ overdue（已過期）→ DM 通知用戶 + 自動刪除
  │    └─ upcoming（未到期）→ 重新排程 asyncio.Task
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
        "service": "expense",        # 要呼叫哪個 service 的 confirm()
        "data": {                    # 傳給 confirm() 的資料
            "date": "2026-03-31",
            "category": "飲食",
            "amount": 120,
            "note": ""
        },
        "expires_at": 1234567890.0   # time.time() + CONFIRMATION_TIMEOUT
    }
}
```

### reminders.json 格式（`core/reminder_manager.py`）

```json
{
  "reminders": [
    {
      "id": "a1b2c3d4",
      "user_id": 123456789,
      "channel_id": 987654321,
      "text": "去丟垃圾",
      "remind_at": "2026-03-31T18:30:00",
      "created_at": "2026-03-31T15:27:00"
    }
  ]
}
```

### Router 分類（`core/router.py`）

```json
{"service": "expense" | "reminder" | "chat"}
```

### ExpenseService LLM 回傳格式

```json
// 成功解析記帳
{
  "intent": "record_expense",
  "data": { "date": "YYYY-MM-DD", "category": "品項", "amount": 120, "note": "" },
  "reply": "確認訊息文字"
}

// 查詢指定日期
{
  "intent": "query_expense",
  "data": { "date": "YYYY-MM-DD" },
  "reply": ""
}

// 無法解析
{
  "intent": "unknown",
  "data": null,
  "reply": "友善的提示文字"
}
```

### ReminderService LLM 回傳格式

```json
// 設定提醒
{ "intent": "set_reminder", "data": {"text": "...", "remind_at": "YYYY-MM-DDTHH:MM:SS"}, "reply": "..." }

// 查詢清單
{ "intent": "list_reminders", "data": null, "reply": "..." }

// 刪除
{ "intent": "delete_reminder", "data": {"id": "a1b2c3d4"}, "reply": "..." }
```

---

## 設定（`.env`）

| 變數 | 預設值 | 說明 |
|------|--------|------|
| `DISCORD_TOKEN` | — | Discord Bot Token |
| `LLM_API_KEY` | — | LLM API 金鑰 |
| `LLM_BASE_URL` | `https://api.openai.com/v1` | 支援任何 OpenAI-compatible API |
| `LLM_MODEL` | `gpt-4o-mini` | 模型名稱 |
| `DB_HOST/USER/PASSWORD/NAME` | — | MySQL 連線資訊 |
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
    intents = ["your_intent"]

    async def handle(self, user_id: int, content: str, context=None) -> ServiceResult:
        # context 包含 {"channel_id": int}
        ...
        return ServiceResult(reply="回覆文字")

    async def confirm(self, user_id: int, pending_data: dict) -> ServiceResult:
        raise NotImplementedError  # 若不需要確認步驟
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

### 步驟 3：在 `core/router.py` 的 `_CLASSIFY_PROMPT` 加入分類

```python
# 在 _CLASSIFY_PROMPT 的分類清單新增：
- "your_service"：描述這個 service 負責的訊息類型

# 回覆格式同步更新：
只回覆：{"service": "expense" | "reminder" | "your_service" | "chat"}
```

---

## 如何新增資料庫操作

在 `db/expense_db.py` 新增函式，遵循現有模式：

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
| Router 分類 | `core/router.py` | 輸出必須是合法 JSON |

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
- `ReminderManager` 使用 in-memory + JSON 檔，不支援多 Bot 實例水平擴展（如需擴展可改用 Redis）
- 每次資料庫操作都建立新連線（無連線池），高流量時可改用 `mysql.connector.pooling`
- 每則訊息會有兩次 LLM 呼叫：router 分類 + service 處理
