"""
資料庫操作層 - 和 web_version 使用同一個 MySQL 資料庫
"""
import mysql.connector
from config import DB_CONFIG


def get_connection():
    conn = mysql.connector.connect(**DB_CONFIG)
    conn.autocommit = True
    return conn


def get_categories() -> list[str]:
    """取得所有類別（依使用頻率排序）"""
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute("""
            SELECT c.name, COUNT(e.id) as usage_count
            FROM categories c
            LEFT JOIN expenses e ON c.name = e.category
            GROUP BY c.name
            ORDER BY usage_count DESC, c.name ASC
        """)
        return [row["name"] for row in cursor.fetchall()]
    finally:
        cursor.close()
        conn.close()


def insert_expense(date: str, category: str, amount: float, note: str = "") -> int:
    """
    新增一筆支出記錄，若類別不存在則自動建立
    回傳新記錄的 ID
    """
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        # 確保類別存在
        cursor.execute("SELECT id FROM categories WHERE name = %s", (category,))
        if not cursor.fetchone():
            cursor.execute("INSERT INTO categories (name) VALUES (%s)", (category,))

        cursor.execute(
            "INSERT INTO expenses (date, category, amount, note) VALUES (%s, %s, %s, %s)",
            (date, category, float(amount), note),
        )
        return cursor.lastrowid
    finally:
        cursor.close()
        conn.close()


def get_expenses_by_date(date: str) -> list[dict]:
    """取得指定日期的所有支出記錄，依 id 排序"""
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            "SELECT id, date, category, amount, note FROM expenses WHERE date = %s ORDER BY id ASC",
            (date,),
        )
        rows = cursor.fetchall()
        for row in rows:
            row["date"] = row["date"].strftime("%Y-%m-%d")
            row["amount"] = float(row["amount"])
        return rows
    finally:
        cursor.close()
        conn.close()


def get_recent_expenses(limit: int = 5) -> list[dict]:
    """取得最近幾筆支出（供查詢功能使用）"""
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            "SELECT id, date, category, amount, note FROM expenses ORDER BY date DESC, id DESC LIMIT %s",
            (limit,),
        )
        rows = cursor.fetchall()
        for row in rows:
            row["date"] = row["date"].strftime("%Y-%m-%d")
            row["amount"] = float(row["amount"])
        return rows
    finally:
        cursor.close()
        conn.close()
