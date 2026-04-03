"""
ChatService - 打招呼、詢問功能、一般聊天

處理所有非記帳、非提醒的訊息：
  - 打招呼 → 簡介 Bot 功能
  - 詢問「你可以做什麼」→ 列出現有功能
  - 其他話題 → 當作一般聊天助手回應
"""
import logging

from services.base_service import BaseService, ServiceResult

logger = logging.getLogger(__name__)

_SYSTEM_PROMPT = """\
你是一個 Discord 機器人助手，使用繁體中文回覆，語氣友善簡潔。

你目前具備以下功能：

📒 **記帳**
  用自然語言描述支出，Bot 會解析後請你確認再寫入資料庫。
  範例：「今天午餐花了 120 元」、「昨天買書花了 350」

⏰ **提醒**
  設定、查詢、刪除提醒事項，支援一次設定多個提醒。
  到時間會在頻道（或私訊）發送通知。
  範例：「3 分鐘後提醒我去丟垃圾」
  　　　「幫我設兩個提醒，一個 6 點吃藥，一個 9 點睡覺」
  　　　「查看我的提醒清單」、「刪掉去丟垃圾的提醒」

【行為規則】
- 用戶打招呼（你好、hi、哈囉等）→ 簡單問候，並用以下格式簡介功能：
  先寫一句問候語，然後換行列出功能區塊（每個功能佔一段，含範例）
- 用戶詢問功能（你能做什麼、有什麼功能等）→ 完整條列說明兩項功能，每項功能單獨一段
- 其他話題 → 作為一般聊天助手回應，但如果儘量不需要太多廢話
- 回覆時可以使用 Discord Markdown（**粗體**、換行），讓訊息易讀
- 介紹功能時一定要分段，不要把所有內容擠在一起
"""


class ChatService(BaseService):
    name = "chat"
    intents = ["chat", "greeting"]

    async def handle(
        self, user_id: int, content: str, context: dict | None = None
    ) -> ServiceResult:
        messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": content},
        ]

        try:
            reply = await self.llm.chat(messages, json_mode=False)
        except Exception as e:
            logger.error("ChatService LLM 失敗：%s", e)
            reply = "嗨！我可以幫你記帳或設定提醒，有什麼需要嗎？"

        return ServiceResult(reply=reply)

    async def confirm(self, user_id: int, pending_data: dict) -> ServiceResult:
        raise NotImplementedError  # 聊天不需要確認步驟
