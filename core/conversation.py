"""
對話狀態管理 - 追蹤每個用戶的 pending 確認項目

目前使用 in-memory dict，重啟後清空。
未來可以改成 Redis 或資料庫以支援多 Bot 實例。
"""
import time
import logging
from config import CONFIRMATION_TIMEOUT

logger = logging.getLogger(__name__)

# 確認關鍵字（用戶回覆這些詞代表「確認」）
CONFIRM_WORDS = {"確認", "ok", "yes", "對", "好", "沒問題", "確定", "y", "是", "送出"}

# 取消關鍵字
CANCEL_WORDS = {"取消", "no", "不", "算了", "cancel", "n", "不要", "否", "放棄"}


class ConversationManager:
    def __init__(self):
        # {user_id: {"service": str, "data": dict, "expires_at": float}}
        self._pending: dict[int, dict] = {}

    def set_pending(self, user_id: int, service_name: str, data: dict) -> None:
        """儲存等待確認的項目"""
        self._pending[user_id] = {
            "service": service_name,
            "data": data,
            "expires_at": time.time() + CONFIRMATION_TIMEOUT,
        }
        logger.debug("設定 pending：user=%s service=%s", user_id, service_name)

    def get_pending(self, user_id: int) -> dict | None:
        """取得 pending 項目，若已超時則自動清除並回傳 None"""
        pending = self._pending.get(user_id)
        if not pending:
            return None
        if time.time() > pending["expires_at"]:
            logger.debug("pending 已超時，自動清除：user=%s", user_id)
            del self._pending[user_id]
            return None
        return pending

    def clear_pending(self, user_id: int) -> None:
        """清除 pending（確認或取消後呼叫）"""
        self._pending.pop(user_id, None)

    @staticmethod
    def is_confirm(text: str) -> bool:
        return text.strip().lower() in CONFIRM_WORDS

    @staticmethod
    def is_cancel(text: str) -> bool:
        return text.strip().lower() in CANCEL_WORDS
