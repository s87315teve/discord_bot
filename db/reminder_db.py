"""
提醒資料庫操作層 - 使用獨立的 reminder 資料庫（同帳號，不同 DB）
"""
import mysql.connector
from config import REMINDER_DB_CONFIG


def get_connection():
    conn = mysql.connector.connect(**REMINDER_DB_CONFIG)
    conn.autocommit = True
    return conn


def ensure_table() -> None:
    """確保 reminders 資料表存在（首次執行時自動建立）"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS reminders (
                id VARCHAR(8) PRIMARY KEY,
                user_id BIGINT NOT NULL,
                channel_id BIGINT NOT NULL,
                text VARCHAR(500) NOT NULL,
                remind_at DATETIME NOT NULL,
                recurrence ENUM('none', 'daily', 'weekly', 'monthly') DEFAULT 'none',
                action_type VARCHAR(50) DEFAULT NULL,
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                INDEX idx_user_id (user_id),
                INDEX idx_remind_at (remind_at)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
        # 若資料表已存在但缺少 action_type 欄位，自動補上
        cursor.execute("""
            SELECT COUNT(*) FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND TABLE_NAME = 'reminders'
              AND COLUMN_NAME = 'action_type'
        """)
        if cursor.fetchone()[0] == 0:
            cursor.execute(
                "ALTER TABLE reminders ADD COLUMN action_type VARCHAR(50) DEFAULT NULL"
            )
    finally:
        cursor.close()
        conn.close()


def insert_reminder(
    reminder_id: str,
    user_id: int,
    channel_id: int,
    text: str,
    remind_at: str,
    recurrence: str = "none",
    action_type: str | None = None,
) -> None:
    """新增一筆提醒記錄"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            """INSERT INTO reminders (id, user_id, channel_id, text, remind_at, recurrence, action_type)
               VALUES (%s, %s, %s, %s, %s, %s, %s)""",
            (reminder_id, user_id, channel_id, text, remind_at, recurrence, action_type),
        )
    finally:
        cursor.close()
        conn.close()


def get_all_reminders() -> list[dict]:
    """取得所有提醒（Bot 啟動時載入用）"""
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            "SELECT id, user_id, channel_id, text, remind_at, recurrence, action_type, created_at "
            "FROM reminders ORDER BY remind_at ASC"
        )
        rows = cursor.fetchall()
        for row in rows:
            row["remind_at"] = row["remind_at"].strftime("%Y-%m-%dT%H:%M:%S")
            row["created_at"] = row["created_at"].strftime("%Y-%m-%dT%H:%M:%S")
            row["user_id"] = int(row["user_id"])
            row["channel_id"] = int(row["channel_id"])
        return rows
    finally:
        cursor.close()
        conn.close()


def delete_reminder(reminder_id: str) -> bool:
    """刪除指定提醒，回傳是否成功"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("DELETE FROM reminders WHERE id = %s", (reminder_id,))
        return cursor.rowcount > 0
    finally:
        cursor.close()
        conn.close()


def update_remind_at(reminder_id: str, new_remind_at: str) -> None:
    """更新提醒時間（重複提醒觸發後重新排程使用）"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "UPDATE reminders SET remind_at = %s WHERE id = %s",
            (new_remind_at, reminder_id),
        )
    finally:
        cursor.close()
        conn.close()
