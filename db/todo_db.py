"""
待辦事項資料庫操作層 - 使用 reminder 資料庫（同帳號，不同資料表）
"""
import uuid
import mysql.connector
from config import REMINDER_DB_CONFIG


def get_connection():
    conn = mysql.connector.connect(**REMINDER_DB_CONFIG)
    conn.autocommit = True
    return conn


def ensure_table() -> None:
    """確保 todos 資料表存在（首次執行時自動建立）"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS todos (
                id VARCHAR(8) PRIMARY KEY,
                user_id BIGINT NOT NULL,
                name VARCHAR(500) NOT NULL,
                importance ENUM('low', 'normal', 'high') DEFAULT 'normal',
                notes TEXT,
                status ENUM('pending', 'done') DEFAULT 'pending',
                created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
                INDEX idx_user_id (user_id),
                INDEX idx_status (status)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        """)
    finally:
        cursor.close()
        conn.close()


def insert_todo(user_id: int, name: str, importance: str = "normal", notes: str = "") -> str:
    """新增一筆待辦事項，回傳 todo_id"""
    todo_id = str(uuid.uuid4())[:8]
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "INSERT INTO todos (id, user_id, name, importance, notes) VALUES (%s, %s, %s, %s, %s)",
            (todo_id, user_id, name, importance, notes or None),
        )
        return todo_id
    finally:
        cursor.close()
        conn.close()


def get_todos(user_id: int, status: str = "pending") -> list[dict]:
    """取得指定用戶的待辦事項（依重要性排序，高→普通→低）"""
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        if status == "all":
            cursor.execute(
                """SELECT * FROM todos WHERE user_id = %s
                   ORDER BY FIELD(importance, 'high', 'normal', 'low'), created_at ASC""",
                (user_id,),
            )
        else:
            cursor.execute(
                """SELECT * FROM todos WHERE user_id = %s AND status = %s
                   ORDER BY FIELD(importance, 'high', 'normal', 'low'), created_at ASC""",
                (user_id, status),
            )
        rows = cursor.fetchall()
        for row in rows:
            row["user_id"] = int(row["user_id"])
            row["created_at"] = row["created_at"].strftime("%Y-%m-%dT%H:%M:%S")
            row["updated_at"] = row["updated_at"].strftime("%Y-%m-%dT%H:%M:%S")
            row["notes"] = row["notes"] or ""
        return rows
    finally:
        cursor.close()
        conn.close()


def get_todo_by_id(todo_id: str) -> dict | None:
    """取得單一待辦事項"""
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute("SELECT * FROM todos WHERE id = %s", (todo_id,))
        row = cursor.fetchone()
        if row:
            row["user_id"] = int(row["user_id"])
            row["created_at"] = row["created_at"].strftime("%Y-%m-%dT%H:%M:%S")
            row["updated_at"] = row["updated_at"].strftime("%Y-%m-%dT%H:%M:%S")
            row["notes"] = row["notes"] or ""
        return row
    finally:
        cursor.close()
        conn.close()


def update_todo(todo_id: str, changes: dict) -> bool:
    """更新待辦事項，changes 可包含 name / importance / notes / status"""
    allowed = {"name", "importance", "notes", "status"}
    updates = {k: v for k, v in changes.items() if k in allowed}
    if not updates:
        return False

    conn = get_connection()
    cursor = conn.cursor()
    try:
        set_clause = ", ".join(f"{k} = %s" for k in updates)
        values = list(updates.values()) + [todo_id]
        cursor.execute(f"UPDATE todos SET {set_clause} WHERE id = %s", values)
        return cursor.rowcount > 0
    finally:
        cursor.close()
        conn.close()


def delete_todo(todo_id: str) -> bool:
    """刪除指定待辦事項，回傳是否成功"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("DELETE FROM todos WHERE id = %s", (todo_id,))
        return cursor.rowcount > 0
    finally:
        cursor.close()
        conn.close()
