"""
記帳服務 - 解析自然語言並寫入資料庫

支援操作：
  - record_expense：新增支出（兩步驟確認）
  - query_expense：查詢指定日期
  - query_monthly：月報表（依類別統計）
  - query_recent：最近幾筆記錄
  - delete_expense：刪除一筆記錄（兩步驟確認）
  - edit_expense：修改一筆記錄（兩步驟確認）
"""
import asyncio
import json
import logging
from datetime import datetime

from services.base_service import BaseService, ServiceResult
from db.expense_db import (
    get_categories,
    get_recent_expenses,
    insert_expense,
    get_expenses_by_date,
    get_expenses_by_month,
    get_monthly_summary,
    get_expenses_by_date_range,
    delete_expense,
    update_expense,
)

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """\
你是一個繁體中文記帳助手，專門幫用戶解析消費資訊並整理成結構化資料。

今天日期：{today}
用戶現有的消費類別：{categories}

最近 10 筆記帳記錄（供刪除/修改時參考 ID）：
{recent_expenses}

【你的任務】
判斷用戶訊息屬於以下意圖之一，輸出對應 JSON。

【輸出格式（七選一）】

(1) 新增支出（需確認）：
{{
  "intent": "record_expense",
  "data": {{"date": "YYYY-MM-DD", "category": "品項", "amount": 金額數字, "note": "備註（無則空字串）"}},
  "reply": "確認訊息"
}}

(2) 查詢指定日期：
{{
  "intent": "query_expense",
  "data": {{"date": "YYYY-MM-DD"}},
  "reply": ""
}}

(3) 查詢月報表（含當月或指定月份）：
{{
  "intent": "query_monthly",
  "data": {{"year_month": "YYYY-MM"}},
  "reply": ""
}}

(4) 查詢最近幾筆：
{{
  "intent": "query_recent",
  "data": {{"limit": 10}},
  "reply": ""
}}

(4b) 查詢一段期間的所有記帳明細（含「這個月」、「上個月」、「某月份」、「X 到 Y 日」等）：
{{
  "intent": "query_date_range",
  "data": {{"start_date": "YYYY-MM-DD", "end_date": "YYYY-MM-DD"}},
  "reply": ""
}}

(5) 刪除一筆記錄（需確認）：
{{
  "intent": "delete_expense",
  "data": {{"id": 記錄ID數字}},
  "reply": "確認訊息（請列出要刪除的記錄詳情）"
}}

(6) 修改一筆記錄（需確認）：
{{
  "intent": "edit_expense",
  "data": {{
    "id": 記錄ID數字,
    "changes": {{"date": "YYYY-MM-DD", "category": "品項", "amount": 金額, "note": "備註"}}
  }},
  "reply": "確認訊息（列出原始內容 → 修改後內容）"
}}

(7) 無法解析：
{{
  "intent": "unknown",
  "data": null,
  "reply": "友善的回覆"
}}

【解析規則】
- date：沒提到日期就用今天 {today}；「昨天」「前天」請換算成實際日期
- category：從用戶現有類別選最接近的；若都不符合就創一個新類別
- amount：必須是純數字，若沒說金額就在 reply 裡詢問
- edit_expense 的 changes 只需包含要修改的欄位，不用全部列出
- delete/edit 需從「最近記帳記錄」中找出對應的 ID
- query_monthly 若未指定月份，year_month 用當月 {year_month}
- query_monthly 若用戶只提月份（未提年份），請從「最近 10 筆記帳記錄」的日期判斷最可能的年份，不要直接用今年

【確認訊息格式（record_expense reply）】
用繁體中文，列出每個欄位，最後一行固定為：
「確認記帳請回覆「確認」，不記帳請回覆「取消」」

範例 reply：
我幫你記這筆：
📅 日期：2026-03-30
🏷️ 品項：飲食
💰 金額：$250
📝 備註：和朋友吃飯

確認記帳請回覆「確認」，不記帳請回覆「取消」
"""


class ExpenseService(BaseService):
    name = "expense"
    description = "記帳、記錄支出、查詢記帳記錄、月報表、最近幾筆、刪除或修改記帳"
    intents = ["record_expense", "query_expense", "query_monthly", "query_recent", "query_date_range", "delete_expense", "edit_expense"]

    async def handle(
        self, user_id: int, content: str, context: dict | None = None
    ) -> ServiceResult:
        today = datetime.now().strftime("%Y-%m-%d")
        year_month = datetime.now().strftime("%Y-%m")
        categories = get_categories()
        cats_str = "、".join(categories) if categories else "（尚無類別，可新建）"

        recent = get_recent_expenses(10)
        if recent:
            recent_lines = [
                f"#{e['id']} {e['date']} {e['category']} ${e['amount']:,.0f}"
                + (f" {e['note']}" if e.get("note") else "")
                for e in recent
            ]
            recent_str = "\n".join(recent_lines)
        else:
            recent_str = "（尚無記帳記錄）"

        system = _SYSTEM_PROMPT.format(
            today=today,
            year_month=year_month,
            categories=cats_str,
            recent_expenses=recent_str,
        )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ]

        result = await self._llm_parse(messages)
        if result is None:
            return ServiceResult(reply="😕 解析失敗，請再描述一次。")

        intent = result.get("intent", "unknown")
        reply = result.get("reply", "")
        data = result.get("data")

        if intent == "record_expense":
            if not data or not data.get("amount") or not data.get("category"):
                return ServiceResult(reply=reply or "請提供品項和金額。")
            return ServiceResult(
                reply=reply,
                pending={"service": self.name, "data": {**data, "action": "record"}},
            )

        if intent == "query_expense":
            if not data or not data.get("date"):
                return ServiceResult(reply=reply or "請告訴我要查詢哪一天的記帳記錄。")
            return await self._query_by_date(data["date"])

        if intent == "query_monthly":
            ym = (data or {}).get("year_month", year_month)
            return self._query_monthly(ym)

        if intent == "query_recent":
            limit = int((data or {}).get("limit", 10))
            return self._query_recent(limit)

        if intent == "query_date_range":
            start = (data or {}).get("start_date")
            end = (data or {}).get("end_date")
            if not start or not end:
                return ServiceResult(reply="請告訴我要查詢哪段期間的記帳記錄。")
            return await self._query_date_range(start, end)

        if intent == "delete_expense":
            if not data or not data.get("id"):
                return ServiceResult(reply=reply or "請告訴我要刪除哪一筆記錄。")
            return ServiceResult(
                reply=reply or f"確認要刪除這筆記錄嗎？\n確認請回覆「確認」，取消請回覆「取消」",
                pending={"service": self.name, "data": {"action": "delete", "id": int(data["id"])}},
            )

        if intent == "edit_expense":
            if not data or not data.get("id") or not data.get("changes"):
                return ServiceResult(reply=reply or "請告訴我要修改哪一筆，以及要改什麼。")
            return ServiceResult(
                reply=reply or f"確認修改這筆記錄嗎？\n確認請回覆「確認」，取消請回覆「取消」",
                pending={"service": self.name, "data": {"action": "edit", "id": int(data["id"]), "changes": data["changes"]}},
            )

        return ServiceResult(reply=reply or "我是記帳機器人，請告訴我你花了多少錢在哪裡！")

    async def confirm(self, user_id: int, pending_data: dict) -> ServiceResult:
        action = pending_data.get("action", "record")

        if action == "record":
            return await self._confirm_record(pending_data)
        if action == "delete":
            return await self._confirm_delete(pending_data)
        if action == "edit":
            return await self._confirm_edit(pending_data)

        return ServiceResult(reply="❌ 未知的操作類型。")

    # ── 確認動作 ──────────────────────────────────────────────────────────

    async def _confirm_record(self, data: dict) -> ServiceResult:
        try:
            new_id = insert_expense(
                date=data["date"],
                category=data["category"],
                amount=data["amount"],
                note=data.get("note", ""),
            )
            amount_str = f"${data['amount']:,.0f}"
            note_line = f"\n📝 {data['note']}" if data.get("note") else ""
            return ServiceResult(
                reply=(
                    f"✅ 記帳成功！（#{new_id}）\n"
                    f"📅 {data['date']}　🏷️ {data['category']}　💰 {amount_str}"
                    f"{note_line}"
                )
            )
        except Exception as e:
            logger.error("寫入資料庫失敗：%s", e)
            return ServiceResult(reply=f"❌ 記帳失敗：{e}")

    async def _confirm_delete(self, data: dict) -> ServiceResult:
        try:
            success = delete_expense(data["id"])
            if success:
                recent = self._query_recent(10)
                return ServiceResult(reply=f"✅ 已刪除記帳記錄（#{data['id']}）。\n\n{recent.reply}")
            return ServiceResult(reply=f"❌ 找不到記錄 #{data['id']}，可能已被刪除。")
        except Exception as e:
            logger.error("刪除記錄失敗：%s", e)
            return ServiceResult(reply=f"❌ 刪除失敗：{e}")

    async def _confirm_edit(self, data: dict) -> ServiceResult:
        try:
            success = update_expense(data["id"], **data["changes"])
            if success:
                changes_str = "、".join(
                    f"{k}→{v}" for k, v in data["changes"].items()
                )
                recent = self._query_recent(10)
                return ServiceResult(
                    reply=f"✅ 已更新記帳記錄（#{data['id']}）：{changes_str}\n\n{recent.reply}"
                )
            return ServiceResult(reply=f"❌ 找不到記錄 #{data['id']}，可能已被刪除。")
        except Exception as e:
            logger.error("更新記錄失敗：%s", e)
            return ServiceResult(reply=f"❌ 更新失敗：{e}")

    # ── 查詢 ──────────────────────────────────────────────────────────────

    async def _query_by_date(self, date: str) -> ServiceResult:
        """查詢指定日期的記帳記錄。"""
        try:
            expenses = get_expenses_by_date(date)
        except Exception as e:
            logger.error("查詢資料庫失敗：%s", e)
            return ServiceResult(reply=f"❌ 查詢失敗：{e}")

        if not expenses:
            return ServiceResult(reply=f"📋 **{date}** 沒有任何記帳記錄。")

        total = sum(e["amount"] for e in expenses)
        lines = [f"📋 **{date} 的記帳記錄**\n"]
        for i, e in enumerate(expenses, 1):
            note_part = f"　📝 {e['note']}" if e.get("note") else ""
            lines.append(f"`{i}.` 🏷️ {e['category']}　💰 **${e['amount']:,.0f}**{note_part}")
        lines.append(f"\n─────────────────")
        lines.append(f"💵 **總金額：${total:,.0f}**（共 {len(expenses)} 筆）")

        return ServiceResult(reply="\n".join(lines))

    async def _query_date_range(self, start_date: str, end_date: str) -> ServiceResult:
        """查詢指定日期區間的所有記帳明細。"""
        try:
            expenses = get_expenses_by_date_range(start_date, end_date)
        except Exception as e:
            logger.error("查詢資料庫失敗：%s", e)
            return ServiceResult(reply=f"❌ 查詢失敗：{e}")

        if not expenses:
            return ServiceResult(reply=f"📋 **{start_date} ～ {end_date}** 沒有任何記帳記錄。")

        total = sum(e["amount"] for e in expenses)
        lines = [f"📋 **{start_date} ～ {end_date} 的記帳記錄**\n"]
        for e in expenses:
            note_part = f"　📝 {e['note']}" if e.get("note") else ""
            lines.append(
                f"`#{e['id']}` 📅 {e['date']}　🏷️ {e['category']}　💰 **${e['amount']:,.0f}**{note_part}"
            )
        lines.append(f"\n─────────────────")
        lines.append(f"💵 **總金額：${total:,.0f}**（共 {len(expenses)} 筆）")

        return ServiceResult(reply="\n".join(lines))

    def _query_monthly(self, year_month: str) -> ServiceResult:
        """查詢月報表（依類別統計）。"""
        try:
            summary = get_monthly_summary(year_month)
        except Exception as e:
            logger.error("查詢月報表失敗：%s", e)
            return ServiceResult(reply=f"❌ 查詢失敗：{e}")

        if not summary["categories"]:
            return ServiceResult(reply=f"📊 **{year_month}** 沒有任何記帳記錄。")

        lines = [f"📊 **{year_month} 月報表**\n"]
        for cat in summary["categories"]:
            lines.append(
                f"🏷️ **{cat['name']}**　💰 ${cat['total']:,.0f}　（{cat['count']} 筆）"
            )
        lines.append(f"\n─────────────────")
        lines.append(f"💵 **本月總支出：${summary['total']:,.0f}**")

        return ServiceResult(reply="\n".join(lines))

    def _query_recent(self, limit: int = 10) -> ServiceResult:
        """查詢最近幾筆記帳記錄。"""
        try:
            expenses = get_recent_expenses(min(limit, 20))
        except Exception as e:
            logger.error("查詢最近記錄失敗：%s", e)
            return ServiceResult(reply=f"❌ 查詢失敗：{e}")

        if not expenses:
            return ServiceResult(reply="📋 目前還沒有任何記帳記錄。")

        lines = [f"📋 **最近 {len(expenses)} 筆記帳記錄**\n"]
        for e in expenses:
            note_part = f"　📝 {e['note']}" if e.get("note") else ""
            lines.append(
                f"`#{e['id']}` 📅 {e['date']}　🏷️ {e['category']}　💰 **${e['amount']:,.0f}**{note_part}"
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
                "expense_yesterday",
                self._action_expense_yesterday,
                "自動顯示昨天的所有支出記錄與總額",
            ),
            (
                "expense_today",
                self._action_expense_today,
                "自動顯示今天截至目前的支出記錄與總額",
            ),
            (
                "expense_monthly",
                self._action_expense_monthly,
                "自動顯示本月的支出統計（依類別分組）",
            ),
        ]

    async def _action_expense_yesterday(self, user_id: int, context: dict | None = None) -> str:
        from datetime import date, timedelta
        yesterday = (date.today() - timedelta(days=1)).strftime("%Y-%m-%d")
        expenses = get_expenses_by_date(yesterday)
        if not expenses:
            return f"昨天（{yesterday}）沒有任何支出記錄。"
        total = sum(e["amount"] for e in expenses)
        lines = [f"昨天（{yesterday}）共花費 **${total:,.0f}**：", ""]
        for e in expenses:
            note_str = f" — {e['note']}" if e.get("note") else ""
            lines.append(f"• {e['category']}　**${e['amount']:,.0f}**{note_str}")
        return "\n".join(lines)

    async def _action_expense_today(self, user_id: int, context: dict | None = None) -> str:
        from datetime import date
        today = date.today().strftime("%Y-%m-%d")
        expenses = get_expenses_by_date(today)
        if not expenses:
            return f"今天（{today}）還沒有任何支出記錄。"
        total = sum(e["amount"] for e in expenses)
        lines = [f"今天（{today}）共花費 **${total:,.0f}**：", ""]
        for e in expenses:
            note_str = f" — {e['note']}" if e.get("note") else ""
            lines.append(f"• {e['category']}　**${e['amount']:,.0f}**{note_str}")
        return "\n".join(lines)

    async def _action_expense_monthly(self, user_id: int, context: dict | None = None) -> str:
        import re
        from datetime import date
        year_month = date.today().strftime("%Y-%m")

        # 嘗試從 context 的 text 欄位解析特定年月（例："2026-03 月份帳本報告"）
        if context and context.get("text"):
            m = re.search(r"(\d{4})-(\d{2})", context["text"])
            if m:
                year_month = m.group(0)

        summary = get_monthly_summary(year_month)
        if not summary["categories"]:
            return f"**{year_month}** 還沒有任何支出記錄。"
        total = summary["total"]
        lines = [f"**{year_month} 月份支出**，共 **${total:,.0f}**：", ""]
        for cat in summary["categories"]:
            lines.append(f"• {cat['name']}：**${cat['total']:,.0f}**（{cat['count']} 筆）")
        return "\n".join(lines)

    # ── LLM 解析（含 retry）──────────────────────────────────────────────

    async def _llm_parse(self, messages: list[dict]) -> dict | None:
        """呼叫 LLM 並解析 JSON，失敗時 retry 一次。"""
        for attempt in range(2):
            try:
                raw = await self.llm.chat(messages, json_mode=True)
                return json.loads(raw)
            except Exception as e:
                if attempt == 0:
                    logger.warning("LLM 解析失敗，重試中：%s", e)
                    await asyncio.sleep(1)
                else:
                    logger.error("LLM 解析重試失敗：%s", e)
        return None
