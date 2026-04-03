"""
ReminderManager - 管理提醒事項的狀態與排程

職責：
  - 記憶體內維護所有提醒
  - 持久化到 reminders.json（Bot 重啟後可還原）
  - 為每個提醒建立 asyncio task，到點時發送 Discord 訊息
  - 重啟時通知用戶哪些提醒已過期
"""
import asyncio
import json
import logging
import uuid
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

REMINDERS_FILE = Path(__file__).parent.parent / "reminders.json"


class ReminderManager:
    def __init__(self):
        # reminder_id -> reminder dict
        self._reminders: dict[str, dict] = {}
        # reminder_id -> asyncio.Task
        self._tasks: dict[str, asyncio.Task] = {}
        self._discord_client = None

    # ── Discord client 注入（on_ready 後設定）─────────────────────────────

    def set_discord_client(self, client) -> None:
        self._discord_client = client

    # ── CRUD ─────────────────────────────────────────────────────────────

    def add(self, user_id: int, channel_id: int, text: str, remind_at: datetime) -> str:
        """新增一個提醒，回傳 reminder_id。"""
        reminder_id = str(uuid.uuid4())[:8]
        self._reminders[reminder_id] = {
            "id": reminder_id,
            "user_id": user_id,
            "channel_id": channel_id,
            "text": text,
            "remind_at": remind_at.isoformat(),
            "created_at": datetime.now().isoformat(),
        }
        self._save()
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

        # 取消對應的 asyncio task
        task = self._tasks.pop(reminder_id, None)
        if task and not task.done():
            task.cancel()

        self._save()
        return True

    # ── 持久化 ────────────────────────────────────────────────────────────

    def _save(self) -> None:
        data = {"reminders": list(self._reminders.values())}
        try:
            REMINDERS_FILE.write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception as e:
            logger.error("儲存提醒失敗：%s", e)

    def load(self) -> tuple[list[dict], list[dict]]:
        """
        從檔案載入提醒。
        回傳 (overdue_list, upcoming_list)
        - overdue：已過期，需通知用戶
        - upcoming：尚未到期，載入到記憶體等待排程
        """
        if not REMINDERS_FILE.exists():
            return [], []

        try:
            data = json.loads(REMINDERS_FILE.read_text(encoding="utf-8"))
            reminders = data.get("reminders", [])
        except Exception as e:
            logger.error("讀取提醒檔案失敗：%s", e)
            return [], []

        now = datetime.now()
        overdue: list[dict] = []
        upcoming: list[dict] = []

        for r in reminders:
            try:
                remind_at = datetime.fromisoformat(r["remind_at"])
            except (KeyError, ValueError):
                continue

            if remind_at <= now:
                overdue.append(r)
            else:
                self._reminders[r["id"]] = r
                upcoming.append(r)

        # 儲存時排除過期的（只保留 upcoming）
        self._save()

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
        """等到時間到，發送 Discord 訊息，然後清除提醒。"""
        remind_at = datetime.fromisoformat(reminder["remind_at"])
        delay = (remind_at - datetime.now()).total_seconds()

        if delay > 0:
            try:
                await asyncio.sleep(delay)
            except asyncio.CancelledError:
                return  # 被 delete() 取消，直接結束

        # 發送提醒訊息
        if self._discord_client:
            await self._send_reminder_message(reminder)

        # 清除記憶體與檔案
        reminder_id = reminder["id"]
        self._reminders.pop(reminder_id, None)
        self._tasks.pop(reminder_id, None)
        self._save()

    async def _send_reminder_message(self, reminder: dict) -> None:
        """嘗試在原頻道發送，失敗則改 DM。"""
        text = reminder["text"]
        user_id = reminder["user_id"]
        channel_id = reminder["channel_id"]

        # 先試原頻道
        channel = self._discord_client.get_channel(channel_id)
        if channel:
            try:
                await channel.send(f"⏰ <@{user_id}> 提醒：**{text}**")
                return
            except Exception as e:
                logger.warning("原頻道發送失敗（%s），改 DM：%s", channel_id, e)

        # 改 DM
        try:
            user = await self._discord_client.fetch_user(user_id)
            await user.send(f"⏰ 提醒：**{text}**")
        except Exception as e:
            logger.error("DM 用戶 %s 失敗：%s", user_id, e)

    # ── 重啟後通知過期提醒 ────────────────────────────────────────────────

    async def notify_overdue(self, overdue: list[dict]) -> None:
        """重啟後，通知用戶哪些提醒已過期（以 DM 發送）。"""
        if not overdue or not self._discord_client:
            return

        # 按 user_id 分組
        by_user: dict[int, list[dict]] = {}
        for r in overdue:
            by_user.setdefault(r["user_id"], []).append(r)

        for user_id, items in by_user.items():
            lines = [f"⚠️ Bot 重啟時發現以下提醒已過期，無法準時提醒你，非常抱歉！"]
            for r in items:
                remind_at_str = r["remind_at"][:16].replace("T", " ")
                lines.append(f"• {remind_at_str}　{r['text']}")
            lines.append("（以上過期提醒已自動刪除）")

            try:
                user = await self._discord_client.fetch_user(user_id)
                await user.send("\n".join(lines))
            except Exception as e:
                logger.error("無法通知用戶 %s 過期提醒：%s", user_id, e)
