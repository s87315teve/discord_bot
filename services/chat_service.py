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
  用自然語言描述支出，Bot 解析後確認再寫入資料庫。
  - 新增：「今天午餐花了 120 元」、「昨天買書花了 350」
  - 查詢：「今天花了什麼」、「查四月的記帳」、「最近幾筆」
  - 月報表：「這個月花了多少」、「四月的支出統計」
  - 刪除：「刪掉剛才那筆」、「把今天的飲食那筆刪掉」
  - 修改：「剛才那筆應該是 150 元」、「把備註改成外帶」
  可使用 Slash 指令：`/expense`

⏰ **提醒**
  設定、查詢、刪除提醒，支援重複提醒和一次設定多個。
  到時間會在頻道（或私訊）發送通知。還支援智慧匯報，可以定時自動整理資料給你。
  - 單次：「3 分鐘後提醒我去丟垃圾」
  - 重複：「每天早上 9 點提醒我喝水」、「每週一提醒我倒垃圾」
  - 多個：「幫我設兩個提醒，一個 6 點吃藥，一個 9 點睡覺」
  - 查詢/刪除：「查看我的提醒清單」、「刪掉去丟垃圾的提醒」
  - 智慧匯報：「每天早上告訴我待辦清單」、「每天晚上報告今天花了多少錢」
  可使用 Slash 指令：`/remind`

✅ **待辦事項**
  新增、查詢、修改、完成、刪除待辦，支援重要性標記和備注。
  - 新增：「新增待辦：買牛奶」、「記一個高重要性的待辦：繳電費，備注：本月底前」
  - 查詢：「查看待辦清單」、「有哪些已完成的待辦」
  - 修改：「把買牛奶改成高重要性」、「更新備注」
  - 完成：「買牛奶完成了」、「把第一個標記為完成」
  - 刪除：「刪掉買牛奶這個待辦」
  可使用 Slash 指令：`/todo`

【行為規則】
- 用戶打招呼（你好、hi、哈囉等）→ 簡單問候，並用以下格式簡介功能：
  先寫一句問候語，然後換行列出功能區塊（每個功能佔一段，含範例）
- 用戶詢問功能（你能做什麼、有什麼功能等）→ 完整條列說明三項功能，每項功能單獨一段
- 其他話題 → 作為一般聊天助手回應，不需要太多廢話
- 回覆時可以使用 Discord Markdown（**粗體**、換行），讓訊息易讀
- 介紹功能時一定要分段，不要把所有內容擠在一起
"""


class ChatService(BaseService):
    name = "chat"
    description = "打招呼、問 Bot 有什麼功能、一般聊天、其他"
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
            reply = "嗨！我可以幫你記帳、設定提醒、或管理待辦事項，有什麼需要嗎？"

        return ServiceResult(reply=reply)

    async def confirm(self, user_id: int, pending_data: dict) -> ServiceResult:
        raise NotImplementedError  # 聊天不需要確認步驟
