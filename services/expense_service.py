"""
記帳服務 - 解析自然語言並寫入資料庫

流程：
  用戶說話 → LLM 解析 → Bot 顯示確認 → 用戶確認 → 寫入 DB
"""
import json
import logging
from datetime import datetime

from services.base_service import BaseService, ServiceResult
from db.expense_db import get_categories, insert_expense

logger = logging.getLogger(__name__)

# ── System Prompt ──────────────────────────────────────────────────────────────
_SYSTEM_PROMPT = """\
你是一個繁體中文記帳助手，專門幫用戶解析消費資訊並整理成結構化資料。

今天日期：{today}
用戶現有的消費類別：{categories}

【你的任務】
判斷用戶訊息是否包含「想記錄一筆支出」的意圖。

【輸出格式】
必須回覆合法 JSON，格式二選一：

(1) 成功解析出支出資訊：
{{
  "intent": "record_expense",
  "data": {{
    "date": "YYYY-MM-DD",
    "category": "品項名稱",
    "amount": 金額數字,
    "note": "備註（無則空字串）"
  }},
  "reply": "確認訊息"
}}

(2) 無法解析（不是記帳請求，或缺少必要資訊）：
{{
  "intent": "unknown",
  "data": null,
  "reply": "友善的回覆"
}}

【解析規則】
- date：沒提到日期就用今天 {today}；「昨天」「前天」請換算成實際日期
- category：從用戶現有類別選最接近的；如果都不符合就創一個新類別
- amount：必須是純數字（不含貨幣符號），若用戶沒說金額就在 reply 裡詢問
- note：可為空字串

【確認訊息格式（reply）】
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
    intents = ["record_expense"]

    async def handle(
        self, user_id: int, content: str, context: dict | None = None
    ) -> ServiceResult:
        today = datetime.now().strftime("%Y-%m-%d")
        categories = get_categories()
        cats_str = "、".join(categories) if categories else "（尚無類別，可新建）"

        system = _SYSTEM_PROMPT.format(today=today, categories=cats_str)

        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": content},
        ]

        try:
            raw = await self.llm.chat(messages, json_mode=True)
            result = json.loads(raw)
        except (json.JSONDecodeError, Exception) as e:
            logger.error("LLM 解析失敗：%s", e)
            return ServiceResult(reply="😕 解析失敗，請再描述一次你的消費。")

        intent = result.get("intent", "unknown")
        reply = result.get("reply", "")

        if intent == "record_expense":
            data = result.get("data")
            # 基本驗證
            if not data or not data.get("amount") or not data.get("category"):
                return ServiceResult(reply=reply or "請提供品項和金額。")

            return ServiceResult(
                reply=reply,
                pending={"service": self.name, "data": data},
            )

        # unknown 或其他 intent
        return ServiceResult(reply=reply or "我是記帳機器人，請告訴我你花了多少錢在哪裡！")

    async def confirm(self, user_id: int, pending_data: dict) -> ServiceResult:
        data = pending_data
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
