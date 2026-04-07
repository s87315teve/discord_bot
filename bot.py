"""
Discord Bot 主入口

啟動方式：
    python bot.py

依賴：先複製 .env.example 為 .env 並填寫設定
"""
import logging
import discord
from discord import app_commands

from config import (
    DISCORD_TOKEN,
    RESPOND_TO_DM,
    REQUIRE_MENTION,
    ALLOWED_CHANNEL_IDS,
)
from core.router import ServiceRouter
from core.conversation import ConversationManager
from core.reminder_manager import ReminderManager
from core.action_registry import ActionRegistry
from services.llm_service import LLMService
from services.expense_service import ExpenseService
from services.reminder_service import ReminderService
from services.todo_service import TodoService
from services.chat_service import ChatService
import db.reminder_db as reminder_db
import db.todo_db as todo_db

# ── Logging 設定 ──────────────────────────────
_MAX_LEN = 1900  # Discord 訊息上限 2000，保留一些緩衝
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
tree = app_commands.CommandTree(client)

# ── 全域實例 ───────────────────────────────────
router = ServiceRouter()
conversations = ConversationManager()
reminder_manager = ReminderManager()


def _split_message(text: str, limit: int = _MAX_LEN) -> list[str]:
    """將過長的訊息依行切成多段，每段不超過 limit 字元。"""
    if len(text) <= limit:
        return [text]
    chunks, current = [], []
    current_len = 0
    for line in text.split("\n"):
        line_len = len(line) + 1  # +1 for newline
        if current_len + line_len > limit and current:
            chunks.append("\n".join(current))
            current, current_len = [], 0
        current.append(line)
        current_len += line_len
    if current:
        chunks.append("\n".join(current))
    return chunks


def setup_services() -> None:
    """初始化並註冊所有服務。要加新功能就在這裡 register。"""
    llm = LLMService()

    # 建立各 service 實例
    expense_svc = ExpenseService(llm)
    todo_svc = TodoService(llm)

    # 建立 ActionRegistry，讓各 service 自行登錄 reminder action
    action_registry = ActionRegistry()
    for svc in [expense_svc, todo_svc]:
        action_registry.register_from_service(svc)

    # 將 registry 注入 ReminderManager（觸發提醒時使用）
    reminder_manager.set_action_registry(action_registry)

    router.set_llm(llm)
    router.register(expense_svc)
    router.register(ReminderService(llm, reminder_manager, action_registry))
    router.register(todo_svc)
    router.register(ChatService(llm), default=True)


# ── Slash Commands ─────────────────────────────

@tree.command(name="expense", description="記帳 - 記錄、查詢、刪除或修改支出")
@app_commands.describe(text="用自然語言描述，例：午餐 120 元 / 查今天的記帳 / 這個月花了多少")
async def slash_expense(interaction: discord.Interaction, text: str):
    await interaction.response.defer()
    context = {"channel_id": interaction.channel_id or 0}
    result = await router.route(interaction.user.id, text, context=context)
    if result.pending:
        conversations.set_pending(
            interaction.user.id,
            result.pending["service"],
            result.pending["data"],
        )
    chunks = _split_message(result.reply)
    await interaction.followup.send(chunks[0])
    for chunk in chunks[1:]:
        await interaction.followup.send(chunk)


@tree.command(name="remind", description="提醒 - 設定、查詢或刪除提醒事項")
@app_commands.describe(text="用自然語言描述，例：30分鐘後提醒我開會 / 每天9點提醒我喝水 / 查看提醒清單")
async def slash_remind(interaction: discord.Interaction, text: str):
    await interaction.response.defer()
    context = {"channel_id": interaction.channel_id or 0}
    result = await router.route(interaction.user.id, text, context=context)
    if result.pending:
        conversations.set_pending(
            interaction.user.id,
            result.pending["service"],
            result.pending["data"],
        )
    chunks = _split_message(result.reply)
    await interaction.followup.send(chunks[0])
    for chunk in chunks[1:]:
        await interaction.followup.send(chunk)


@tree.command(name="todo", description="待辦事項 - 新增、查詢、修改、完成或刪除待辦")
@app_commands.describe(text="用自然語言描述，例：新增待辦：買牛奶 / 查看待辦清單 / 把第一個標記完成")
async def slash_todo(interaction: discord.Interaction, text: str):
    await interaction.response.defer()
    context = {"channel_id": interaction.channel_id or 0}
    result = await router.route(interaction.user.id, text, context=context)
    if result.pending:
        conversations.set_pending(
            interaction.user.id,
            result.pending["service"],
            result.pending["data"],
        )
    chunks = _split_message(result.reply)
    await interaction.followup.send(chunks[0])
    for chunk in chunks[1:]:
        await interaction.followup.send(chunk)


@tree.command(name="report", description="月報表 - 查看指定月份的支出統計（預設為本月）")
@app_commands.describe(year_month="年月，格式 YYYY-MM，例：2026-04（留空為本月）")
async def slash_report(interaction: discord.Interaction, year_month: str = ""):
    from datetime import datetime
    await interaction.response.defer()
    if not year_month:
        year_month = datetime.now().strftime("%Y-%m")
    expense_svc = router.get_service("expense")
    if expense_svc:
        result = expense_svc._query_monthly(year_month)
    else:
        from services.base_service import ServiceResult
        result = ServiceResult(reply="❌ 記帳服務不可用。")
    chunks = _split_message(result.reply)
    await interaction.followup.send(chunks[0])
    for chunk in chunks[1:]:
        await interaction.followup.send(chunk)


# ── Bot 事件 ───────────────────────────────────

@client.event
async def on_ready() -> None:
    logger.info("🤖 Bot 上線：%s (ID: %s)", client.user, client.user.id)

    # 確保 reminder 資料表存在
    try:
        reminder_db.ensure_table()
        logger.info("✅ reminder 資料表確認完成")
    except Exception as e:
        logger.error("❌ reminder 資料表初始化失敗：%s", e)

    # 確保 todo 資料表存在
    try:
        todo_db.ensure_table()
        logger.info("✅ todo 資料表確認完成")
    except Exception as e:
        logger.error("❌ todo 資料表初始化失敗：%s", e)

    # 注入 Discord client 到 ReminderManager
    reminder_manager.set_discord_client(client)

    # 載入持久化的提醒，取得過期與待執行清單
    overdue, upcoming = reminder_manager.load()

    if overdue:
        logger.info("發現 %d 個過期提醒，通知用戶", len(overdue))
        await reminder_manager.notify_overdue(overdue)

    if upcoming:
        reminder_manager.schedule_all()
        logger.info("已排程 %d 個提醒", len(upcoming))

    # 同步 slash commands
    try:
        synced = await tree.sync()
        logger.info("✅ 已同步 %d 個 slash commands", len(synced))
    except Exception as e:
        logger.error("❌ slash commands 同步失敗：%s", e)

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

    # ── 處理等待確認的狀態 ──
    pending = conversations.get_pending(user_id)

    if pending:
        if conversations.is_confirm(content):
            service = router.get_service(pending["service"])
            if service:
                async with message.channel.typing():
                    result = await service.confirm(user_id, pending["data"])
                conversations.clear_pending(user_id)
                chunks = _split_message(result.reply)
                await message.reply(chunks[0])
                for chunk in chunks[1:]:
                    await message.channel.send(chunk)
            return

        elif conversations.is_cancel(content):
            conversations.clear_pending(user_id)
            await message.reply("❌ 已取消。")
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

    chunks = _split_message(result.reply)
    await message.reply(chunks[0])
    for chunk in chunks[1:]:
        await message.channel.send(chunk)


# ── 啟動 ───────────────────────────────────────

if __name__ == "__main__":
    if not DISCORD_TOKEN:
        logger.error("❌ 請在 .env 設定 DISCORD_TOKEN")
        raise SystemExit(1)

    setup_services()
    logger.info("🚀 啟動 Bot...")
    client.run(DISCORD_TOKEN, log_handler=None)
