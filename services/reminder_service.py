"""
ReminderService - 提醒功能服務

支援操作：
  - set_reminder：設定提醒（支援單次或重複）
  - list_reminders：查詢目前所有提醒
  - delete_reminder：刪除指定提醒
  - batch：一次設定或刪除多個提醒

不需要確認流程，解析後直接執行。
"""
import asyncio
import json
import logging
from datetime import datetime

from services.base_service import BaseService, ServiceResult
from core.reminder_manager import ReminderManager

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """\
你是一個提醒助手，使用繁體中文。現在時間：{now}

用戶目前的提醒事項：
{reminders_text}

判斷用戶訊息的意圖，必須回覆合法 JSON，格式五選一：

(1) 設定提醒（單次或重複）：
{{
  "intent": "set_reminder",
  "data": {{
    "text": "提醒說明（如：每日待辦提醒）",
    "remind_at": "YYYY-MM-DDTHH:MM:SS",
    "recurrence": "none",
    "action_type": null
  }},
  "reply": "好的，我會在 XX 時提醒你：XX"
}}
recurrence 可選值：
- "none"    單次提醒（預設）
- "daily"   每天重複
- "weekly"  每週重複
- "monthly" 每月重複

action_type 可選值（智慧匯報，觸發時自動查詢資料並組成訊息）：
{action_types_text}

【action_type 判斷規則】
- 用戶說「告訴我待辦」「列出待辦清單」「每天待辦提醒」等 → 選擇 action_type = "todo_summary"
- 用戶說「昨天花了多少」「報告昨日消費」等 → action_type = "expense_yesterday"
- 用戶說「今天花了多少」「今日支出」等 → action_type = "expense_today"
- 用戶說「月報表」「每月統計」「這個月花了多少」等（不指定特定月份）→ action_type = "expense_monthly"
- 用戶指定特定月份（如「3月份」「2月份」「上個月」）→ action_type = "expense_monthly"，
  且 text 欄位必須包含 YYYY-MM 格式的年月，例：text = "2026-03 月份帳本報告"
- 其他一般提醒（純文字通知）→ action_type = null

(2) 查詢提醒清單：
{{
  "intent": "list_reminders",
  "data": null,
  "reply": "你目前的提醒事項..."
}}

(3) 刪除提醒（根據用戶描述從清單中找出對應 ID，需回覆確認訊息）：
{{
  "intent": "delete_reminder",
  "data": {{"id": "提醒ID"}},
  "reply": "確認要刪除這個提醒嗎？\\n⏰ YYYY-MM-DD HH:MM - **提醒內容**\\n確認請回覆「確認」，取消請回覆「取消」"
}}

(4) 多個操作（用戶一次要設定或刪除多個提醒）：
{{
  "intent": "batch",
  "actions": [
    {{"intent": "set_reminder", "data": {{"text": "提醒內容A", "remind_at": "YYYY-MM-DDTHH:MM:SS", "recurrence": "none", "action_type": null}}}},
    {{"intent": "set_reminder", "data": {{"text": "待辦清單", "remind_at": "YYYY-MM-DDTHH:MM:SS", "recurrence": "daily", "action_type": "todo_summary"}}}},
    {{"intent": "delete_reminder", "data": {{"id": "提醒ID"}}}}
  ],
  "reply": "好的，已為你完成以下操作：\\n1. ⏰ XX 時提醒：AA\\n2. 🤖 每天 YY 時自動匯報待辦清單"
}}

(5) 無法判斷或缺少資訊：
{{
  "intent": "unknown",
  "data": null,
  "reply": "友善說明"
}}

【解析規則 - 何時使用 batch】
- 用戶在同一句話中提到「兩個」「三個」等多個時間點或事項時，使用 batch
- batch 的 actions 只能包含 set_reminder 與 delete_reminder
- batch 的 delete_reminder 直接執行，不需二次確認

【解析規則 - remind_at】
- "3分鐘後" → 現在時間 + 3分鐘
- "半小時後" → 現在時間 + 30分鐘
- "6點半" / "下午6點半" → 今天 18:30（若已過則明天 18:30）
- "早上9點" → 今天 09:00（若已過則明天 09:00）
- "明天早上9點" → 明天 09:00
- text 欄位提取提醒的主要內容（去除時間描述）

【解析規則 - recurrence】
- "每天提醒我" / "每日" → "daily"
- "每週" / "每星期" → "weekly"
- "每月" / "每個月" → "monthly"
- 未提到重複 → "none"

【解析規則 - 清單顯示（reply）】
- list_reminders：若無提醒，回覆「目前沒有任何提醒事項」
- list_reminders：有提醒時，格式為「1. YYYY-MM-DD HH:MM 提醒內容」（重複提醒加上 🔁 標籤，智慧匯報加上 🤖 標籤）

【解析規則 - 刪除】
- 根據用戶描述（內容、順序、時間）對應到提醒清單中的項目
- 找不到對應項目時，intent 改為 "unknown" 並詢問用戶
"""


class ReminderService(BaseService):
    name = "reminder"
    description = "設定提醒、查詢提醒、刪除提醒、查提醒清單、重複提醒（每天/每週/每月）、智慧匯報（每天告訴我待辦/昨日消費/今日消費/月報表）"
    intents = ["set_reminder", "list_reminders", "delete_reminder"]

    def __init__(self, llm, reminder_manager: ReminderManager, action_registry=None):
        super().__init__(llm)
        self.manager = reminder_manager
        self._action_registry = action_registry

    async def handle(
        self, user_id: int, content: str, context: dict | None = None
    ) -> ServiceResult:
        now = datetime.now()
        now_str = now.strftime("%Y-%m-%dT%H:%M:%S")

        _action_labels = {
            "todo_summary": "🤖 待辦清單",
            "expense_yesterday": "🤖 昨日消費",
            "expense_today": "🤖 今日消費",
            "expense_monthly": "🤖 月報表",
        }
        _recur_labels = {"daily": "每天", "weekly": "每週", "monthly": "每月"}

        user_reminders = self.manager.get_user_reminders(user_id)
        if user_reminders:
            lines = []
            for i, r in enumerate(user_reminders, 1):
                remind_at_str = r["remind_at"][:16].replace("T", " ")
                recurrence = r.get("recurrence", "none")
                action_type = r.get("action_type")
                recur_str = f" [{_recur_labels[recurrence]}]" if recurrence != "none" else ""
                action_str = f" [{_action_labels[action_type]}]" if action_type in _action_labels else ""
                lines.append(f"{i}. [ID:{r['id']}] {remind_at_str} - {r['text']}{recur_str}{action_str}")
            reminders_text = "\n".join(lines)
        else:
            reminders_text = "（目前沒有任何提醒）"

        if self._action_registry:
            action_types_text = self._action_registry.build_prompt_section()
        else:
            action_types_text = "- null  一般文字提醒（預設）"

        system = _SYSTEM_PROMPT.format(
            now=now_str,
            reminders_text=reminders_text,
            action_types_text=action_types_text,
        )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ]

        result = await self._llm_parse(messages)
        if result is None:
            return ServiceResult(reply="😕 解析失敗，請再說一次。")

        intent = result.get("intent", "unknown")
        reply = result.get("reply", "")
        data = result.get("data")

        if intent == "set_reminder":
            return await self._handle_set(user_id, context, data, reply)

        if intent == "list_reminders":
            return ServiceResult(reply=reply or "目前沒有任何提醒事項。")

        if intent == "delete_reminder":
            return self._handle_delete(user_id, data, reply)

        if intent == "batch":
            return await self._handle_batch(user_id, context, result, reply)

        return ServiceResult(reply=reply or "我是提醒助手，你可以叫我設定提醒、查詢提醒或刪除提醒。")

    async def confirm(self, user_id: int, pending_data: dict) -> ServiceResult:
        action = pending_data.get("action")

        if action == "delete":
            reminder_id = pending_data.get("id", "")
            success = self.manager.delete(reminder_id, user_id)
            if not success:
                return ServiceResult(reply="❌ 找不到該提醒，可能已被刪除或不屬於你。")

            # 顯示剩餘提醒清單
            remaining = self.manager.get_user_reminders(user_id)
            if not remaining:
                return ServiceResult(reply="✅ 已刪除提醒。\n\n目前沒有任何提醒事項。")

            _recur_labels = {"daily": "每天", "weekly": "每週", "monthly": "每月"}
            _action_labels = {
                "todo_summary": "🤖 待辦清單",
                "expense_yesterday": "🤖 昨日消費",
                "expense_today": "🤖 今日消費",
                "expense_monthly": "🤖 月報表",
            }
            lines = ["✅ 已刪除提醒。\n\n**目前提醒清單：**"]
            for i, r in enumerate(remaining, 1):
                remind_at_str = r["remind_at"][:16].replace("T", " ")
                recurrence = r.get("recurrence", "none")
                action_type = r.get("action_type")
                recur_str = f" [{_recur_labels[recurrence]}]" if recurrence != "none" else ""
                action_str = f" [{_action_labels[action_type]}]" if action_type in _action_labels else ""
                lines.append(f"{i}. {remind_at_str} - {r['text']}{recur_str}{action_str}")
            return ServiceResult(reply="\n".join(lines))

        return ServiceResult(reply="❌ 未知操作。")

    # ── 內部處理 ─────────────────────────────────────────────────────────

    async def _handle_set(
        self,
        user_id: int,
        context: dict | None,
        data: dict | None,
        reply: str,
    ) -> ServiceResult:
        if not data:
            return ServiceResult(reply="請告訴我要提醒什麼，以及什麼時候提醒。")

        text = data.get("text", "").strip()
        remind_at_str = data.get("remind_at", "")
        recurrence = data.get("recurrence", "none")
        action_type = data.get("action_type") or None  # 空字串轉為 None

        if not text or not remind_at_str:
            return ServiceResult(reply="請告訴我要提醒什麼，以及什麼時候提醒。")

        try:
            remind_at = datetime.fromisoformat(remind_at_str)
        except ValueError:
            return ServiceResult(reply="😕 無法解析提醒時間，請再說一次（例：3分鐘後、下午6點半）。")

        if remind_at <= datetime.now():
            return ServiceResult(reply="⚠️ 指定的時間已過去，請設定未來的時間。")

        channel_id = (context or {}).get("channel_id", 0)
        reminder_id = self.manager.add(
            user_id, channel_id, text, remind_at, recurrence, action_type
        )
        self.manager.schedule_new(reminder_id)

        logger.info(
            "新增提醒 %s：%s @ %s（重複：%s，action：%s）",
            reminder_id, text, remind_at_str, recurrence, action_type,
        )
        return ServiceResult(reply=reply or f"⏰ 好的，我會在 {remind_at_str[:16]} 提醒你：{text}")

    async def _handle_batch(
        self,
        user_id: int,
        context: dict | None,
        result: dict,
        reply: str,
    ) -> ServiceResult:
        actions = result.get("actions", [])
        if not actions:
            return ServiceResult(reply=reply or "沒有可執行的操作。")

        errors = []
        for action in actions:
            action_intent = action.get("intent")
            action_data = action.get("data")

            if action_intent == "set_reminder":
                sub = await self._handle_set(user_id, context, action_data, "")
                if not sub.reply.startswith("⏰"):
                    errors.append(sub.reply)
            elif action_intent == "delete_reminder":
                rid = (action_data or {}).get("id", "")
                if rid:
                    success = self._delete_directly(user_id, rid)
                    if not success:
                        errors.append(f"❌ 找不到提醒 {rid}，可能已被刪除或不屬於你。")
                else:
                    errors.append("❌ 找不到提醒 ID。")

        if errors:
            error_text = "\n".join(errors)
            return ServiceResult(reply=f"{reply}\n\n⚠️ 部分操作失敗：\n{error_text}")

        return ServiceResult(reply=reply or "✅ 已完成所有操作。")

    def _handle_delete(
        self,
        user_id: int,
        data: dict | None,
        reply: str,
    ) -> ServiceResult:
        if not data:
            return ServiceResult(reply="請告訴我要刪除哪一個提醒。")

        reminder_id = data.get("id", "")
        if not reminder_id:
            return ServiceResult(reply="找不到對應的提醒，請再說清楚一點。")

        # 確認提醒存在
        reminders = self.manager.get_user_reminders(user_id)
        target = next((r for r in reminders if r["id"] == reminder_id), None)
        if not target:
            return ServiceResult(reply="❌ 找不到該提醒，可能已被刪除或不屬於你。")

        remind_at_str = target["remind_at"][:16].replace("T", " ")
        confirm_reply = reply or (
            f"確認要刪除這個提醒嗎？\n"
            f"⏰ {remind_at_str} - **{target['text']}**\n"
            f"確認請回覆「確認」，取消請回覆「取消」"
        )
        return ServiceResult(
            reply=confirm_reply,
            pending={"service": self.name, "data": {"action": "delete", "id": reminder_id}},
        )

    def _delete_directly(self, user_id: int, reminder_id: str) -> bool:
        """batch 操作內部直接刪除用，不走確認流程。"""
        return self.manager.delete(reminder_id, user_id)

    async def _llm_parse(self, messages: list[dict]) -> dict | None:
        """呼叫 LLM 並解析 JSON，失敗時 retry 一次。"""
        for attempt in range(2):
            try:
                raw = await self.llm.chat(messages, json_mode=True)
                return json.loads(raw)
            except Exception as e:
                if attempt == 0:
                    logger.warning("ReminderService LLM 失敗，重試中：%s", e)
                    await asyncio.sleep(1)
                else:
                    logger.error("ReminderService LLM 重試失敗：%s", e)
        return None
