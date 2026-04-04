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


def get_recent_expenses(limit: int = 10) -> list[dict]:
    """取得最近幾筆支出"""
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


def get_monthly_summary(year_month: str) -> dict:
    """
    取得指定月份的支出統計，依類別分組。
    year_month 格式：'YYYY-MM'
    回傳：{"year_month": "...", "total": 1234.0, "categories": [{"name": "飲食", "total": 500.0, "count": 3}, ...]}
    """
    start = year_month + "-01"
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT category AS name, SUM(amount) AS total, COUNT(*) AS count
            FROM expenses
            WHERE date >= %s AND date < DATE_ADD(%s, INTERVAL 1 MONTH)
            GROUP BY category
            ORDER BY total DESC
            """,
            (start, start),
        )
        rows = cursor.fetchall()
        for row in rows:
            row["total"] = float(row["total"])
        total = sum(r["total"] for r in rows)
        return {"year_month": year_month, "total": total, "categories": rows}
    finally:
        cursor.close()
        conn.close()


def get_expenses_by_month(year_month: str) -> list[dict]:
    """取得指定月份的所有支出記錄"""
    start = year_month + "-01"
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT id, date, category, amount, note
            FROM expenses
            WHERE date >= %s AND date < DATE_ADD(%s, INTERVAL 1 MONTH)
            ORDER BY date ASC, id ASC
            """,
            (start, start),
        )
        rows = cursor.fetchall()
        for row in rows:
            row["date"] = row["date"].strftime("%Y-%m-%d")
            row["amount"] = float(row["amount"])
        return rows
    finally:
        cursor.close()
        conn.close()


def get_expenses_by_date_range(start_date: str, end_date: str) -> list[dict]:
    """取得指定日期區間的所有支出記錄"""
    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        cursor.execute(
            """
            SELECT id, date, category, amount, note
            FROM expenses
            WHERE date BETWEEN %s AND %s
            ORDER BY date ASC, id ASC
            """,
            (start_date, end_date),
        )
        rows = cursor.fetchall()
        for row in rows:
            row["date"] = row["date"].strftime("%Y-%m-%d")
            row["amount"] = float(row["amount"])
        return rows
    finally:
        cursor.close()
        conn.close()


def delete_expense(expense_id: int) -> bool:
    """刪除指定 ID 的支出記錄，回傳是否成功"""
    conn = get_connection()
    cursor = conn.cursor()
    try:
        cursor.execute("DELETE FROM expenses WHERE id = %s", (expense_id,))
        return cursor.rowcount > 0
    finally:
        cursor.close()
        conn.close()


def update_expense(expense_id: int, **changes) -> bool:
    """
    更新指定 ID 的支出記錄。
    changes 可包含：date, category, amount, note
    若 category 有變動，自動確保類別存在。
    回傳是否成功。
    """
    allowed = {"date", "category", "amount", "note"}
    updates = {k: v for k, v in changes.items() if k in allowed}
    if not updates:
        return False

    conn = get_connection()
    cursor = conn.cursor(dictionary=True)
    try:
        # 若類別有變動，確保類別存在
        if "category" in updates:
            cursor.execute("SELECT id FROM categories WHERE name = %s", (updates["category"],))
            if not cursor.fetchone():
                cursor.execute("INSERT INTO categories (name) VALUES (%s)", (updates["category"],))

        set_clause = ", ".join(f"{k} = %s" for k in updates)
        values = list(updates.values()) + [expense_id]
        cursor.execute(f"UPDATE expenses SET {set_clause} WHERE id = %s", values)
        return cursor.rowcount > 0
    finally:
        cursor.close()
        conn.close()
