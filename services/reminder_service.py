"""
ReminderService - 提醒功能服務

支援三種操作：
  - set_reminder：設定提醒（支援「N分鐘後」「6點半」「明天9點」等自然語言）
  - list_reminders：查詢目前所有提醒
  - delete_reminder：刪除指定提醒

不需要確認流程，解析後直接執行。
"""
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

(1) 設定單一提醒：
{{
  "intent": "set_reminder",
  "data": {{"text": "提醒內容", "remind_at": "YYYY-MM-DDTHH:MM:SS"}},
  "reply": "好的，我會在 XX 時提醒你：XX"
}}

(2) 查詢提醒清單：
{{
  "intent": "list_reminders",
  "data": null,
  "reply": "你目前的提醒事項..."
}}

(3) 刪除提醒（根據用戶描述從清單中找出對應 ID）：
{{
  "intent": "delete_reminder",
  "data": {{"id": "提醒ID"}},
  "reply": "已刪除提醒：XX"
}}

(4) 多個操作（用戶一次要設定或刪除多個提醒）：
{{
  "intent": "batch",
  "actions": [
    {{"intent": "set_reminder", "data": {{"text": "提醒內容A", "remind_at": "YYYY-MM-DDTHH:MM:SS"}}}},
    {{"intent": "set_reminder", "data": {{"text": "提醒內容B", "remind_at": "YYYY-MM-DDTHH:MM:SS"}}}},
    {{"intent": "delete_reminder", "data": {{"id": "提醒ID"}}}}
  ],
  "reply": "好的，已為你完成以下操作：\\n1. ⏰ XX 時提醒：AA\\n2. ⏰ YY 時提醒：BB"
}}

(5) 無法判斷或缺少資訊：
{{
  "intent": "unknown",
  "data": null,
  "reply": "友善說明"
}}

【解析規則 - 何時使用 batch】
- 用戶在同一句話中提到「兩個」「三個」等多個時間點或事項時，使用 batch
- batch 的 actions 只能包含 set_reminder 與 delete_reminder，不能包含 list_reminders 或 batch
- 若所有操作都是同類型但很清楚，仍用 batch 列出所有項目

【解析規則 - remind_at】
- "3分鐘後" → 現在時間 + 3分鐘
- "半小時後" → 現在時間 + 30分鐘
- "6點半" / "下午6點半" → 今天 18:30（若已過則明天 18:30）
- "早上9點" → 今天 09:00（若已過則明天 09:00）
- "明天早上9點" → 明天 09:00
- text 欄位提取提醒的主要內容（去除時間描述）

【解析規則 - 清單顯示（reply）】
- list_reminders：若無提醒，回覆「目前沒有任何提醒事項」
- list_reminders：有提醒時，格式為「1. HH:MM 提醒內容」（只顯示時間，不顯示 ID）

【解析規則 - 刪除】
- 根據用戶描述（內容、順序、時間）對應到提醒清單中的項目
- 找不到對應項目時，intent 改為 "unknown" 並詢問用戶
"""


class ReminderService(BaseService):
    name = "reminder"
    intents = ["set_reminder", "list_reminders", "delete_reminder"]

    def __init__(self, llm, reminder_manager: ReminderManager):
        super().__init__(llm)
        self.manager = reminder_manager

    async def handle(
        self, user_id: int, content: str, context: dict | None = None
    ) -> ServiceResult:
        now = datetime.now()
        now_str = now.strftime("%Y-%m-%dT%H:%M:%S")

        # 組建用戶提醒清單給 LLM 參考
        user_reminders = self.manager.get_user_reminders(user_id)
        if user_reminders:
            lines = []
            for i, r in enumerate(user_reminders, 1):
                remind_at_str = r["remind_at"][:16].replace("T", " ")
                lines.append(f"{i}. [ID:{r['id']}] {remind_at_str} - {r['text']}")
            reminders_text = "\n".join(lines)
        else:
            reminders_text = "（目前沒有任何提醒）"

        system = _SYSTEM_PROMPT.format(now=now_str, reminders_text=reminders_text)

        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ]

        try:
            raw = await self.llm.chat(messages, json_mode=True)
            result = json.loads(raw)
        except Exception as e:
            logger.error("ReminderService LLM 失敗：%s", e)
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
        raise NotImplementedError  # 提醒不需要確認步驟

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

        if not text or not remind_at_str:
            return ServiceResult(reply="請告訴我要提醒什麼，以及什麼時候提醒。")

        try:
            remind_at = datetime.fromisoformat(remind_at_str)
        except ValueError:
            return ServiceResult(reply="😕 無法解析提醒時間，請再說一次（例：3分鐘後、下午6點半）。")

        if remind_at <= datetime.now():
            return ServiceResult(reply="⚠️ 指定的時間已過去，請設定未來的時間。")

        channel_id = (context or {}).get("channel_id", 0)
        reminder_id = self.manager.add(user_id, channel_id, text, remind_at)
        self.manager.schedule_new(reminder_id)

        logger.info("新增提醒 %s：%s @ %s", reminder_id, text, remind_at_str)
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
                # _handle_set 回傳錯誤時 reply 不含 ⏰，記錄下來
                if not sub.reply.startswith("⏰"):
                    errors.append(sub.reply)
            elif action_intent == "delete_reminder":
                sub = self._handle_delete(user_id, action_data, "")
                if "❌" in sub.reply:
                    errors.append(sub.reply)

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

        success = self.manager.delete(reminder_id, user_id)
        if success:
            logger.info("刪除提醒 %s（用戶 %s）", reminder_id, user_id)
            return ServiceResult(reply=reply or f"✅ 已刪除提醒。")
        else:
            return ServiceResult(reply="❌ 找不到該提醒，可能已被刪除或不屬於你。")
