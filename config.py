"""
Bot 設定 - 所有設定從 .env 讀取
複製 .env.example 為 .env 並填入實際值
"""
import os
from dotenv import load_dotenv

load_dotenv()

# ── Discord ───────────────────────────────────
DISCORD_TOKEN: str = os.getenv("DISCORD_TOKEN", "")

# ── LLM（OpenAI-compatible API）──────────────
LLM_API_KEY: str = os.getenv("LLM_API_KEY", "")
LLM_BASE_URL: str = os.getenv("LLM_BASE_URL", "https://api.openai.com/v1")
LLM_MODEL: str = os.getenv("LLM_MODEL", "gpt-4o-mini")

# ── 資料庫 ───────────────────────────────────
DB_CONFIG: dict = {
    "host":     os.getenv("DB_HOST", "localhost"),
    "user":     os.getenv("DB_USER", ""),
    "password": os.getenv("DB_PASSWORD", ""),
    "database": os.getenv("DB_NAME", ""),
}

# 提醒功能使用獨立資料庫（同帳號，不同 DB）
REMINDER_DB_CONFIG: dict = {
    "host":     os.getenv("DB_HOST", "localhost"),
    "user":     os.getenv("DB_USER", ""),
    "password": os.getenv("DB_PASSWORD", ""),
    "database": os.getenv("REMINDER_DB_NAME", ""),
}

# ── Bot 行為 ──────────────────────────────────
# 允許回應的頻道 ID（空 list = 所有頻道）
_channel_ids = os.getenv("ALLOWED_CHANNEL_IDS", "")
ALLOWED_CHANNEL_IDS: list[int] = (
    [int(x.strip()) for x in _channel_ids.split(",") if x.strip()]
    if _channel_ids else []
)

RESPOND_TO_DM: bool = os.getenv("RESPOND_TO_DM", "true").lower() == "true"
REQUIRE_MENTION: bool = os.getenv("REQUIRE_MENTION", "false").lower() == "true"
CONFIRMATION_TIMEOUT: int = int(os.getenv("CONFIRMATION_TIMEOUT", "60"))
