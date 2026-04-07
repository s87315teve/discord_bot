"""
ActionRegistry - 智慧匯報動作登錄機制

各 Service 透過 get_reminder_actions() 向此 Registry 登錄 action_type，
ReminderManager 觸發提醒時呼叫 registry.execute() 取得訊息主體，
ReminderService 的 system prompt 也從 registry.build_prompt_section() 動態產生說明。

新增有 reminder action 的 Service 只需：
  1. 實作 get_reminder_actions() → list[tuple[str, handler, str]]
  2. 在 bot.py setup_services() 裡呼叫 action_registry.register_from_service(svc)
  無需修改 reminder_manager.py 或 reminder_service.py。

Handler 簽名：
  async def handler(user_id: int) -> str
  只回傳訊息主體文字（不含 ⏰ 前綴與提醒標題），由 ReminderManager 統一加上。
"""
from __future__ import annotations
from typing import Callable, Awaitable

# Handler 簽名：async def handler(user_id: int, context: dict | None = None) -> str
ActionHandler = Callable[[int, "dict | None"], Awaitable[str]]


class ActionRegistry:
    def __init__(self):
        # action_type -> {"handler": ActionHandler, "description": str}
        self._actions: dict[str, dict] = {}

    def register(
        self,
        action_type: str,
        handler: ActionHandler,
        description: str,
    ) -> None:
        """
        登錄一個 reminder action。

        description 會出現在 ReminderService 的 system prompt 裡，
        讓 LLM 知道這個 action_type 的用途與觸發時機。
        """
        self._actions[action_type] = {"handler": handler, "description": description}

    def register_from_service(self, service) -> None:
        """
        從 Service 物件批次登錄。
        Service 需實作 get_reminder_actions() -> list[tuple[str, handler, str]]
        """
        if not hasattr(service, "get_reminder_actions"):
            return
        for action_type, handler, description in service.get_reminder_actions():
            self.register(action_type, handler, description)

    async def execute(
        self, action_type: str, user_id: int, context: dict | None = None
    ) -> str | None:
        """
        執行指定 action，回傳訊息主體文字。
        context 可傳入提醒的額外資訊（如 text）供 handler 使用。
        找不到 action_type 時回傳 None（讓 caller 決定 fallback 行為）。
        """
        entry = self._actions.get(action_type)
        if entry:
            return await entry["handler"](user_id, context)
        return None

    def build_prompt_section(self) -> str:
        """
        產生給 LLM 的 action_type 可選值說明段落，
        供 ReminderService 的 system prompt 動態插入。
        """
        lines = ["- null              一般文字提醒（預設）"]
        for action_type, entry in self._actions.items():
            lines.append(f'- "{action_type}"    {entry["description"]}')
        return "\n".join(lines)

    def all_action_types(self) -> list[str]:
        return list(self._actions.keys())

    def is_registered(self, action_type: str) -> bool:
        return action_type in self._actions
