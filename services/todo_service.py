"""
TodoService - 待辦事項管理服務

支援操作：
  - add_todo：新增待辦（直接執行，不需確認）
  - list_todos：查詢待辦清單（可篩選狀態）
  - edit_todo：修改待辦名稱、重要性或備注（需確認）
  - complete_todo：標記完成（需確認）
  - delete_todo：刪除待辦（需確認）
"""
import asyncio
import json
import logging

from services.base_service import BaseService, ServiceResult
import db.todo_db as todo_db

logger = logging.getLogger(__name__)

_IMPORTANCE_LABEL = {"low": "低", "normal": "普通", "high": "高"}
_IMPORTANCE_EMOJI = {"low": "🟢", "normal": "🟡", "high": "🔴"}

_SYSTEM_PROMPT = """\
你是一個待辦事項助手，使用繁體中文。

用戶目前的待辦事項（未完成）：
{todos_text}

判斷用戶訊息的意圖，必須回覆合法 JSON，格式六選一：

(1) 新增待辦（直接執行，不需確認）：
{{
  "intent": "add_todo",
  "data": {{
    "name": "待辦名稱",
    "importance": "normal",
    "notes": ""
  }},
  "reply": "✅ 已新增待辦：**待辦名稱**"
}}
importance 可選值："low"（低）、"normal"（普通，預設）、"high"（高）
notes 未提及則為空字串 ""

(2) 查詢待辦清單：
{{
  "intent": "list_todos",
  "data": {{"status": "pending"}},
  "reply": ""
}}
status 可選值："pending"（未完成，預設）、"done"（已完成）、"all"（全部）

(3) 修改待辦（需確認）：
{{
  "intent": "edit_todo",
  "data": {{
    "id": "待辦ID",
    "changes": {{"name": "新名稱", "importance": "high", "notes": "新備注"}}
  }},
  "reply": "確認要將 **舊名稱** 修改為以下內容嗎？\\n名稱：新名稱\\n重要性：高\\n確認請回覆「確認」，取消請回覆「取消」"
}}
changes 只包含要修改的欄位。

(4) 標記完成（需確認）：
{{
  "intent": "complete_todo",
  "data": {{"id": "待辦ID"}},
  "reply": "確認要將 **待辦名稱** 標記為完成嗎？\\n確認請回覆「確認」，取消請回覆「取消」"
}}

(5) 刪除待辦（需確認）：
{{
  "intent": "delete_todo",
  "data": {{"id": "待辦ID"}},
  "reply": "確認要刪除待辦 **待辦名稱** 嗎？\\n確認請回覆「確認」，取消請回覆「取消」"
}}

(6) 無法判斷：
{{
  "intent": "unknown",
  "data": null,
  "reply": "友善說明"
}}

【解析規則】
- 重要性未提及 → importance 用 "normal"
- 備注未提及 → notes 為 ""
- 修改／完成／刪除：根據用戶描述（名稱、順序）從清單找出對應 ID
- 找不到對應項目時：intent 改為 "unknown" 並詢問用戶
- reply 使用 Discord Markdown 格式：**粗體**、*斜體*
"""


class TodoService(BaseService):
    name = "todo"
    description = "新增待辦事項、查詢待辦清單、修改待辦、標記待辦完成、刪除待辦（to-do list）"
    intents = ["add_todo", "list_todos", "edit_todo", "complete_todo", "delete_todo"]

    async def handle(
        self, user_id: int, content: str, context: dict | None = None
    ) -> ServiceResult:
        todos = todo_db.get_todos(user_id, status="pending")
        if todos:
            lines = []
            for i, t in enumerate(todos, 1):
                imp = _IMPORTANCE_LABEL.get(t["importance"], "普通")
                emoji = _IMPORTANCE_EMOJI.get(t["importance"], "🟡")
                note_str = f"　*{t['notes']}*" if t.get("notes") else ""
                lines.append(
                    f"{i}. [ID:{t['id']}] {emoji} **{t['name']}**（重要性：{imp}）{note_str}"
                )
            todos_text = "\n".join(lines)
        else:
            todos_text = "（目前沒有任何待辦事項）"

        system = _SYSTEM_PROMPT.format(todos_text=todos_text)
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

        if intent == "add_todo":
            return self._handle_add(user_id, data, reply)

        if intent == "list_todos":
            return self._handle_list(user_id, data)

        if intent == "edit_todo":
            if not data or not data.get("id"):
                return ServiceResult(reply="找不到對應的待辦事項，請說明清楚一點。")
            return ServiceResult(
                reply=reply,
                pending={"service": "todo", "data": {"action": "edit", **data}},
            )

        if intent == "complete_todo":
            if not data or not data.get("id"):
                return ServiceResult(reply="找不到對應的待辦事項，請說明清楚一點。")
            return ServiceResult(
                reply=reply,
                pending={"service": "todo", "data": {"action": "complete", "id": data["id"]}},
            )

        if intent == "delete_todo":
            if not data or not data.get("id"):
                return ServiceResult(reply="找不到對應的待辦事項，請說明清楚一點。")
            return ServiceResult(
                reply=reply,
                pending={"service": "todo", "data": {"action": "delete", "id": data["id"]}},
            )

        return ServiceResult(
            reply=reply or "我是待辦事項助手，你可以叫我新增、查詢、修改、完成或刪除待辦事項。"
        )

    async def confirm(self, user_id: int, pending_data: dict) -> ServiceResult:
        action = pending_data.get("action")

        if action == "edit":
            todo_id = pending_data.get("id")
            changes = pending_data.get("changes", {})
            success = todo_db.update_todo(todo_id, changes)
            if success:
                remaining = self._handle_list(user_id, {"status": "pending"})
                return ServiceResult(reply=f"✅ 已修改待辦事項。\n\n{remaining.reply}")
            return ServiceResult(reply="❌ 修改失敗，找不到該待辦事項。")

        if action == "complete":
            todo_id = pending_data.get("id")
            success = todo_db.update_todo(todo_id, {"status": "done"})
            if success:
                remaining = self._handle_list(user_id, {"status": "pending"})
                return ServiceResult(reply=f"✅ 已標記為完成！\n\n{remaining.reply}")
            return ServiceResult(reply="❌ 標記失敗，找不到該待辦事項。")

        if action == "delete":
            todo_id = pending_data.get("id")
            success = todo_db.delete_todo(todo_id)
            if success:
                remaining = self._handle_list(user_id, {"status": "pending"})
                return ServiceResult(reply=f"✅ 已刪除待辦事項。\n\n{remaining.reply}")
            return ServiceResult(reply="❌ 刪除失敗，找不到該待辦事項。")

        return ServiceResult(reply="❌ 未知操作。")

    # ── 內部處理 ──────────────────────────────────────────────────────────

    def _handle_add(self, user_id: int, data: dict | None, reply: str) -> ServiceResult:
        if not data or not data.get("name"):
            return ServiceResult(reply="請告訴我待辦事項的名稱。")

        name = data["name"].strip()
        importance = data.get("importance", "normal")
        notes = data.get("notes", "") or ""

        if importance not in ("low", "normal", "high"):
            importance = "normal"

        todo_db.insert_todo(user_id, name, importance, notes)
        emoji = _IMPORTANCE_EMOJI.get(importance, "🟡")
        return ServiceResult(reply=reply or f"✅ 已新增待辦：{emoji} **{name}**")

    def _handle_list(self, user_id: int, data: dict | None) -> ServiceResult:
        status = (data or {}).get("status", "pending")
        if status not in ("pending", "done", "all"):
            status = "pending"

        todos = todo_db.get_todos(user_id, status=status)

        status_label = {"pending": "未完成", "done": "已完成", "all": "所有"}.get(status, "")

        if not todos:
            return ServiceResult(reply=f"目前沒有任何{status_label}的待辦事項。")

        lines = [f"**{status_label}待辦事項（共 {len(todos)} 項）**", ""]
        for i, t in enumerate(todos, 1):
            imp = _IMPORTANCE_LABEL.get(t["importance"], "普通")
            emoji = _IMPORTANCE_EMOJI.get(t["importance"], "🟡")
            note_str = f"\n　*{t['notes']}*" if t.get("notes") else ""
            done_str = " ✓" if t["status"] == "done" else ""
            lines.append(
                f"{i}. {emoji} **{t['name']}**（{imp}）{done_str}{note_str}"
            )

        return ServiceResult(reply="\n".join(lines))

    # ── Reminder Action Handlers ──────────────────────────────────────────

    def get_reminder_actions(self) -> list[tuple[str, object, str]]:
        """
        回傳此 service 提供的 reminder action 清單，供 ActionRegistry 登錄。
        格式：[(action_type, async_handler, llm_description), ...]
        """
        return [
            (
                "todo_summary",
                self._action_todo_summary,
                "自動列出用戶未完成的待辦事項清單",
            ),
        ]

    async def _action_todo_summary(self, user_id: int, context: dict | None = None) -> str:
        todos = todo_db.get_todos(user_id, status="pending")
        if not todos:
            return "目前沒有任何待辦事項！🎉"
        _emoji = {"low": "🟢", "normal": "🟡", "high": "🔴"}
        lines = []
        for i, t in enumerate(todos, 1):
            emoji = _emoji.get(t["importance"], "🟡")
            note_str = f" — *{t['notes']}*" if t.get("notes") else ""
            lines.append(f"{i}. {emoji} **{t['name']}**{note_str}")
        return "\n".join(lines)

    # ── LLM ──────────────────────────────────────────────────────────────

    async def _llm_parse(self, messages: list[dict]) -> dict | None:
        """呼叫 LLM 並解析 JSON，失敗時 retry 一次。"""
        for attempt in range(2):
            try:
                raw = await self.llm.chat(messages, json_mode=True)
                return json.loads(raw)
            except Exception as e:
                if attempt == 0:
                    logger.warning("TodoService LLM 失敗，重試中：%s", e)
                    await asyncio.sleep(1)
                else:
                    logger.error("TodoService LLM 重試失敗：%s", e)
        return None
