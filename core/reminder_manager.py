"""
ReminderManager - 管理提醒事項的狀態與排程

職責：
  - 記憶體內維護所有提醒（以 reminder_id 為 key 的 dict）
  - 持久化到 MySQL（REMINDER_DB_NAME 資料庫）
  - 為每個提醒建立 asyncio task，到點時發送 Discord 訊息
  - 重啟時通知用戶哪些提醒已過期
  - 支援重複提醒（daily / weekly / monthly），觸發後自動重新排程
"""
import asyncio
import logging
import uuid
from datetime import datetime, timedelta

import db.reminder_db as reminder_db

logger = logging.getLogger(__name__)

_RECURRENCE_LABELS = {
    "daily":   "每天",
    "weekly":  "每週",
    "monthly": "每月",
}


def _next_recurrence(remind_at: datetime, recurrence: str) -> datetime:
    """計算重複提醒的下一次時間"""
    if recurrence == "daily":
        return remind_at + timedelta(days=1)
    if recurrence == "weekly":
        return remind_at + timedelta(weeks=1)
    if recurrence == "monthly":
        month = remind_at.month + 1
        year = remind_at.year + (month - 1) // 12
        month = (month - 1) % 12 + 1
        # 處理月底天數問題（例如 1/31 → 2/28）
        import calendar
        max_day = calendar.monthrange(year, month)[1]
        day = min(remind_at.day, max_day)
        return remind_at.replace(year=year, month=month, day=day)
    return remind_at


class ReminderManager:
    def __init__(self):
        # reminder_id -> reminder dict
        self._reminders: dict[str, dict] = {}
        # reminder_id -> asyncio.Task
        self._tasks: dict[str, asyncio.Task] = {}
        self._discord_client = None
        self._action_registry = None

    # ── 注入（on_ready / setup_services 後設定）──────────────────────────

    def set_discord_client(self, client) -> None:
        self._discord_client = client

    def set_action_registry(self, registry) -> None:
        self._action_registry = registry

    # ── CRUD ─────────────────────────────────────────────────────────────

    def add(
        self,
        user_id: int,
        channel_id: int,
        text: str,
        remind_at: datetime,
        recurrence: str = "none",
        action_type: str | None = None,
    ) -> str:
        """新增一個提醒，回傳 reminder_id。"""
        reminder_id = str(uuid.uuid4())[:8]
        remind_at_str = remind_at.isoformat()
        self._reminders[reminder_id] = {
            "id": reminder_id,
            "user_id": user_id,
            "channel_id": channel_id,
            "text": text,
            "remind_at": remind_at_str,
            "recurrence": recurrence,
            "action_type": action_type,
            "created_at": datetime.now().isoformat(),
        }
        reminder_db.insert_reminder(
            reminder_id, user_id, channel_id, text, remind_at_str, recurrence, action_type
        )
        return reminder_id

    def get_user_reminders(self, user_id: int) -> list[dict]:
        """取得指定用戶的所有待提醒事項（按時間排序）。"""
        reminders = [r for r in self._reminders.values() if r["user_id"] == user_id]
        return sorted(reminders, key=lambda r: r["remind_at"])

    def delete(self, reminder_id: str, user_id: int) -> bool:
        """刪除指定 ID 的提醒。user_id 用於驗證擁有者，回傳是否成功。"""
        reminder = self._reminders.get(reminder_id)
        if not reminder or reminder["user_id"] != user_id:
            return False

        del self._reminders[reminder_id]

        task = self._tasks.pop(reminder_id, None)
        if task and not task.done():
            task.cancel()

        reminder_db.delete_reminder(reminder_id)
        return True

    # ── 啟動時載入 ────────────────────────────────────────────────────────

    def load(self) -> tuple[list[dict], list[dict]]:
        """
        從資料庫載入提醒。
        回傳 (overdue_list, upcoming_list)
        - overdue：已過期，需通知用戶
        - upcoming：尚未到期，載入到記憶體等待排程
        """
        try:
            all_reminders = reminder_db.get_all_reminders()
        except Exception as e:
            logger.error("讀取提醒資料庫失敗：%s", e)
            return [], []

        now = datetime.now()
        overdue: list[dict] = []
        upcoming: list[dict] = []

        for r in all_reminders:
            try:
                remind_at = datetime.fromisoformat(r["remind_at"])
            except (KeyError, ValueError):
                continue

            if remind_at <= now:
                overdue.append(r)
                reminder_db.delete_reminder(r["id"])
            else:
                self._reminders[r["id"]] = r
                upcoming.append(r)

        logger.info(
            "載入提醒：%d 個過期，%d 個待執行",
            len(overdue), len(upcoming),
        )
        return overdue, upcoming

    # ── 排程 ─────────────────────────────────────────────────────────────

    def schedule_all(self) -> None:
        """為記憶體中所有提醒建立 asyncio task（on_ready 後呼叫）。"""
        for reminder in list(self._reminders.values()):
            self._schedule_one(reminder)

    def schedule_new(self, reminder_id: str) -> None:
        """為剛新增的提醒建立 asyncio task。"""
        reminder = self._reminders.get(reminder_id)
        if reminder:
            self._schedule_one(reminder)

    def _schedule_one(self, reminder: dict) -> None:
        task = asyncio.create_task(
            self._fire_reminder(reminder),
            name=f"reminder-{reminder['id']}",
        )
        self._tasks[reminder["id"]] = task

    async def _fire_reminder(self, reminder: dict) -> None:
        """等到時間到，發送 Discord 訊息，然後處理（刪除或重新排程）。"""
        remind_at = datetime.fromisoformat(reminder["remind_at"])
        delay = (remind_at - datetime.now()).total_seconds()

        if delay > 0:
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                return

        if self._discord_client:
            try:
                await self._send_reminder_message(reminder)
            except Exception as e:
                logger.error("發送提醒 %s 時發生錯誤：%s", reminder.get("id"), e)

        reminder_id = reminder["id"]
        recurrence = reminder.get("recurrence", "none")

        if recurrence != "none":
            # 計算下一次時間並重新排程
            next_at = _next_recurrence(remind_at, recurrence)
            next_at_str = next_at.isoformat()

            self._reminders[reminder_id]["remind_at"] = next_at_str
            reminder_db.update_remind_at(reminder_id, next_at_str)

            self._tasks.pop(reminder_id, None)
            self._schedule_one(self._reminders[reminder_id])
            logger.info("重複提醒 %s 已重新排程至 %s", reminder_id, next_at_str)
        else:
            self._reminders.pop(reminder_id, None)
            self._tasks.pop(reminder_id, None)
            reminder_db.delete_reminder(reminder_id)

    async def _send_reminder_message(self, reminder: dict) -> None:
        """嘗試在原頻道發送，失敗則改 DM。"""
        user_id = reminder["user_id"]
        channel_id = reminder["channel_id"]
        action_type = reminder.get("action_type")

        if action_type:
            channel_msg = await self._build_action_message(
                user_id, action_type, reminder["text"], reminder, mention=True
            )
            dm_msg = await self._build_action_message(
                user_id, action_type, reminder["text"], reminder, mention=False
            )
        else:
            text = reminder["text"]
            recurrence = reminder.get("recurrence", "none")
            recur_label = _RECURRENCE_LABELS.get(recurrence, "")
            recur_suffix = f"　🔁 {recur_label}" if recur_label else ""
            channel_msg = f"⏰ <@{user_id}> 提醒：**{text}**{recur_suffix}"
            dm_msg = f"⏰ 提醒：**{text}**{recur_suffix}"

        channel = self._discord_client.get_channel(channel_id)
        if channel:
            try:
                await channel.send(channel_msg)
                return
            except Exception as e:
                logger.warning("原頻道發送失敗（%s），改 DM：%s", channel_id, e)

        try:
            user = await self._discord_client.fetch_user(user_id)
            await user.send(dm_msg)
        except Exception as e:
            logger.error("DM 用戶 %s 失敗：%s", user_id, e)

    async def _build_action_message(
        self, user_id: int, action_type: str, text: str, reminder: dict, mention: bool = True
    ) -> str:
        """透過 ActionRegistry 動態產生智慧匯報訊息。"""
        header = f"⏰ <@{user_id}> **{text}**" if mention else f"⏰ **{text}**"

        if self._action_registry:
            context = {"text": reminder.get("text", ""), "reminder": reminder}
            body = await self._action_registry.execute(action_type, user_id, context)
            if body is not None:
                return f"{header}\n{body}"

        # action_type 未登錄或 registry 未設定，退回純文字
        logger.warning("未登錄的 action_type：%s", action_type)
        return header

    # ── 重啟後通知過期提醒 ────────────────────────────────────────────────

    async def notify_overdue(self, overdue: list[dict]) -> None:
        """重啟後，通知用戶哪些提醒已過期（以 DM 發送）。"""
        if not overdue or not self._discord_client:
            return

        by_user: dict[int, list[dict]] = {}
        for r in overdue:
            by_user.setdefault(r["user_id"], []).append(r)

        for user_id, items in by_user.items():
            lines = ["⚠️ Bot 重啟時發現以下提醒已過期，無法準時提醒你，非常抱歉！"]
            for r in items:
                remind_at_str = r["remind_at"][:16].replace("T", " ")
                lines.append(f"• {remind_at_str}　{r['text']}")
            lines.append("（以上過期提醒已自動刪除）")

            try:
                user = await self._discord_client.fetch_user(user_id)
                await user.send("\n".join(lines))
            except Exception as e:
                logger.error("無法通知用戶 %s 過期提醒：%s", user_id, e)
