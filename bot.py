"""
Discord Bot 主入口

啟動方式：
    python bot.py

依賴：先複製 .env.example 為 .env 並填寫設定
"""
import logging
import discord

from config import (
    DISCORD_TOKEN,
    RESPOND_TO_DM,
    REQUIRE_MENTION,
    ALLOWED_CHANNEL_IDS,
)
from core.router import ServiceRouter
from core.conversation import ConversationManager
from core.reminder_manager import ReminderManager
from services.llm_service import LLMService
from services.expense_service import ExpenseService
from services.reminder_service import ReminderService
from services.chat_service import ChatService

# ── Logging 設定 ──────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("bot")

# ── Discord Client ─────────────────────────────
intents = discord.Intents.default()
intents.message_content = True  # 需要在 Developer Portal 開啟 Message Content Intent
client = discord.Client(intents=intents)

# ── 全域實例 ───────────────────────────────────
router = ServiceRouter()
conversations = ConversationManager()
reminder_manager = ReminderManager()


def setup_services() -> None:
    """初始化並註冊所有服務。要加新功能就在這裡 register。"""
    llm = LLMService()

    router.set_llm(llm)
    router.register(ExpenseService(llm))
    router.register(ReminderService(llm, reminder_manager))
    router.register(ChatService(llm), default=True)


# ── Bot 事件 ───────────────────────────────────

@client.event
async def on_ready() -> None:
    logger.info("🤖 Bot 上線：%s (ID: %s)", client.user, client.user.id)

    # 注入 Discord client 到 ReminderManager
    reminder_manager.set_discord_client(client)

    # 載入持久化的提醒，取得過期與待執行清單
    overdue, upcoming = reminder_manager.load()

    # 通知用戶過期的提醒
    if overdue:
        logger.info("發現 %d 個過期提醒，通知用戶", len(overdue))
        await reminder_manager.notify_overdue(overdue)

    # 為待執行的提醒建立 asyncio task
    if upcoming:
        reminder_manager.schedule_all()
        logger.info("已排程 %d 個提醒", len(upcoming))

    await client.change_presence(
        activity=discord.Activity(
            type=discord.ActivityType.listening,
            name="你的消費 💰",
        )
    )


@client.event
async def on_message(message: discord.Message) -> None:
    # 忽略 Bot 自己的訊息
    if message.author.bot:
        return

    is_dm = isinstance(message.channel, discord.DMChannel)
    is_mention = client.user in message.mentions

    # ── 判斷是否要回應這則訊息 ──
    if is_dm:
        if not RESPOND_TO_DM:
            return
    else:
        # 伺服器訊息
        if ALLOWED_CHANNEL_IDS and message.channel.id not in ALLOWED_CHANNEL_IDS:
            return
        if REQUIRE_MENTION and not is_mention:
            return

    # 去除 @Bot mention 前綴，取出實際內容
    content = message.content
    if is_mention:
        content = content.replace(f"<@{client.user.id}>", "").replace(f"<@!{client.user.id}>", "")
    content = content.strip()

    if not content:
        await message.reply("嗨！告訴我你今天花了什麼錢，或是要設定提醒嗎？")
        return

    user_id = message.author.id

    # ── 處理等待確認的狀態（目前僅 expense 會用到）──
    pending = conversations.get_pending(user_id)

    if pending:
        if conversations.is_confirm(content):
            service = router.get_service(pending["service"])
            if service:
                async with message.channel.typing():
                    result = await service.confirm(user_id, pending["data"])
                conversations.clear_pending(user_id)
                await message.reply(result.reply)
            return

        elif conversations.is_cancel(content):
            conversations.clear_pending(user_id)
            await message.reply("❌ 已取消，不記帳。")
            return

        else:
            # 用戶說了其他話，清除舊的 pending，當作新訊息處理
            conversations.clear_pending(user_id)

    # ── 正常訊息處理 ──
    context = {"channel_id": message.channel.id}

    async with message.channel.typing():
        result = await router.route(user_id, content, context=context)

    if result.pending:
        conversations.set_pending(
            user_id,
            result.pending["service"],
            result.pending["data"],
        )

    await message.reply(result.reply)


# ── 啟動 ───────────────────────────────────────

if __name__ == "__main__":
    if not DISCORD_TOKEN:
        logger.error("❌ 請在 .env 設定 DISCORD_TOKEN")
        raise SystemExit(1)

    setup_services()
    logger.info("🚀 啟動 Bot...")
    client.run(DISCORD_TOKEN, log_handler=None)
