"""
Web Dashboard - 記帳 & 提醒事項管理介面
啟動：python dashboard.py
預設埠：5000
"""
from flask import Flask, jsonify, request, render_template, abort
from datetime import date, datetime
import sys
import os

# 讓 db/ 和 config.py 可以被 import
sys.path.insert(0, os.path.dirname(__file__))

import db.expense_db as expense_db
import db.reminder_db as reminder_db

app = Flask(__name__)


# ── 頁面 ──────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


# ── Expense API ───────────────────────────────────────────────────────────────

@app.route("/api/expenses")
def api_get_expenses():
    month = request.args.get("month")          # YYYY-MM
    start = request.args.get("start")          # YYYY-MM-DD
    end   = request.args.get("end")            # YYYY-MM-DD
    limit = request.args.get("limit", type=int)

    if month:
        rows = expense_db.get_expenses_by_month(month)
    elif start and end:
        rows = expense_db.get_expenses_by_date_range(start, end)
    elif limit:
        rows = expense_db.get_recent_expenses(limit)
    else:
        # 預設：本月
        month = date.today().strftime("%Y-%m")
        rows = expense_db.get_expenses_by_month(month)

    return jsonify(rows)


@app.route("/api/expenses/summary")
def api_expense_summary():
    month = request.args.get("month", date.today().strftime("%Y-%m"))
    summary = expense_db.get_monthly_summary(month)
    return jsonify(summary)


@app.route("/api/expenses", methods=["POST"])
def api_create_expense():
    data = request.get_json(force=True)
    required = {"date", "category", "amount"}
    if not required.issubset(data):
        abort(400, "Missing fields: date, category, amount")
    new_id = expense_db.insert_expense(
        date=data["date"],
        category=data["category"],
        amount=float(data["amount"]),
        note=data.get("note", ""),
    )
    return jsonify({"id": new_id}), 201


@app.route("/api/expenses/<int:expense_id>", methods=["PUT"])
def api_update_expense(expense_id):
    data = request.get_json(force=True)
    allowed = {"date", "category", "amount", "note"}
    changes = {k: v for k, v in data.items() if k in allowed}
    if not changes:
        abort(400, "No valid fields to update")
    ok = expense_db.update_expense(expense_id, **changes)
    if not ok:
        abort(404, "Expense not found")
    return jsonify({"ok": True})


@app.route("/api/expenses/<int:expense_id>", methods=["DELETE"])
def api_delete_expense(expense_id):
    ok = expense_db.delete_expense(expense_id)
    if not ok:
        abort(404, "Expense not found")
    return jsonify({"ok": True})


@app.route("/api/categories")
def api_categories():
    cats = expense_db.get_categories()
    return jsonify(cats)


# ── Reminder API ──────────────────────────────────────────────────────────────

@app.route("/api/reminders")
def api_get_reminders():
    reminder_db.ensure_table()
    rows = reminder_db.get_all_reminders()
    return jsonify(rows)


@app.route("/api/reminders/<reminder_id>", methods=["DELETE"])
def api_delete_reminder(reminder_id):
    ok = reminder_db.delete_reminder(reminder_id)
    if not ok:
        abort(404, "Reminder not found")
    return jsonify({"ok": True})


# ── 啟動 ──────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.getenv("DASHBOARD_PORT", 5000))
    print(f"Dashboard running at http://localhost:{port}")
    app.run(debug=True, port=port)
