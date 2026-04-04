"""
BaseService - 所有服務的抽象基類

新增功能只需繼承這個類別並實作 handle() / confirm() 即可。
範例：
    class QueryService(BaseService):
        name = "query"
        intents = ["query_expense", "monthly_summary"]

        async def handle(self, user_id, content, context):
            ...

        async def confirm(self, user_id, pending_data):
            ...  # 如果不需要確認步驟，直接 raise NotImplementedError
"""
from __future__ import annotations
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from services.llm_service import LLMService


class ServiceResult:
    """handle() 回傳的標準格式"""

    def __init__(
        self,
        reply: str,
        pending: dict | None = None,
    ):
        self.reply = reply
        # pending 不為 None 時，代表需要等用戶確認
        # 格式：{"service": "service_name", "data": {...}}
        self.pending = pending

    def to_dict(self) -> dict:
        return {"reply": self.reply, "pending": self.pending}


class BaseService:
    name: str = "base"          # 唯一識別名稱
    description: str = ""       # 用於 router 動態組分類 prompt 的描述
    intents: list[str] = []     # 這個服務負責的 intent

    def __init__(self, llm: "LLMService"):
        self.llm = llm

    async def handle(self, user_id: int, content: str, context: dict | None = None) -> ServiceResult:
        """
        處理用戶訊息的主要入口。
        回傳 ServiceResult；若 pending 不為 None，Bot 會等待用戶確認。
        """
        raise NotImplementedError

    async def confirm(self, user_id: int, pending_data: dict) -> ServiceResult:
        """
        用戶回覆「確認」後執行的動作。
        若此服務不需要確認流程，可以不實作（直接在 handle 裡執行）。
        """
        raise NotImplementedError

    def can_handle(self, intent: str) -> bool:
        return intent in self.intents
