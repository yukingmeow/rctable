#!/usr/bin/env python3
"""Runnable RC reservation scheduling system.

Run:
    python rc_reservation_app.py

Optional:
    RC_DB_PATH=instance/rc_reservation.sqlite python rc_reservation_app.py
    RC_TEMPLATE_XLSX=../../.tmp_extract/template_schedule.xlsx python rc_reservation_app.py
"""

from __future__ import annotations

import html
import os
import sqlite3
import sys
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote_plus, urlparse
from wsgiref.simple_server import make_server

try:
    from openpyxl import Workbook, load_workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
except ImportError:  # pragma: no cover - only used for a friendly runtime message.
    Workbook = None
    load_workbook = None


BASE_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("RC_DB_PATH", BASE_DIR / "instance" / "rc_reservation.sqlite"))
TEMPLATE_PATH = Path(
    os.getenv("RC_TEMPLATE_XLSX", BASE_DIR.parent.parent / ".tmp_extract" / "template_schedule.xlsx")
)
EXPORT_DIR = BASE_DIR / "exports"

STATUS_PENDING = "pending"
STATUS_CONFIRMED = "confirmed"
STATUS_REJECTED = "rejected"
STATUS_CANCELLED = "cancelled"
STATUS_COMPLETED = "completed"

STATUS_LABELS = {
    STATUS_PENDING: "待确认",
    STATUS_CONFIRMED: "已确认",
    STATUS_REJECTED: "已驳回",
    STATUS_CANCELLED: "已取消",
    STATUS_COMPLETED: "已完成",
}

SLOTS = [
    ("10-12", "10:00-12:00", "10～12"),
    ("13-15", "13:00-15:00", "1～3"),
    ("15-17", "15:00-17:00", "3～5"),
    ("17-19", "17:00-19:00", "5～7"),
]

TASKS = [
    ("书本归位", "aloha", "non_scoring", 1),
    ("盖章定位", "aloha", "non_scoring", 2),
    ("擦黑板", "aloha", "non_scoring", 3),
    ("小勺舀取", "aloha", "non_scoring", 4),
    ("软布包裹", "aloha", "non_scoring", 5),
    ("物品打包", "aloha", "non_scoring", 6),
    ("涂抹果酱", "aloha", "non_scoring", 7),
    ("文具盒放入书包", "aloha", "non_scoring", 8),
    ("打包牙具盒", "aloha", "non_scoring", 9),
    ("粘毛器粘脏东西", "aloha", "non_scoring", 10),
    ("叠衣服", "W1", "scoring", 11),
    ("整理化妆桌", "W1", "scoring", 12),
    ("放笔筒", "W1", "scoring", 13),
    ("双手托盘", "W1", "scoring", 14),
    ("叠碗", "W1", "scoring", 15),
    ("开抽屉放物", "W1", "scoring", 16),
    ("鞋子归位", "W1", "scoring", 17),
    ("打结", "W1", "scoring", 18),
    ("挂衣服", "W1", "scoring", 19),
    ("餐具摆放", "W1", "scoring", 20),
    ("整理桌面", "W1", "scoring", 21),
    ("垃圾分类", "W1", "scoring", 22),
    ("门把手开门", "W1", "scoring", 23),
    ("插拔电源", "W1", "scoring", 24),
    ("抽纸递送", "W1", "scoring", 25),
    ("杯子归位", "W1", "scoring", 26),
    ("药盒整理", "W1", "scoring", 27),
    ("玩具收纳", "W1", "scoring", 28),
    ("清洁桌面", "W1", "scoring", 29),
    ("遥控器归位", "W1", "scoring", 30),
]

DEFAULT_MACHINES = [("aloha", 4), ("W1", 5)]


def db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with closing(db()) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS machines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                capacity INTEGER NOT NULL CHECK (capacity > 0),
                enabled INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                machine_id INTEGER NOT NULL REFERENCES machines(id),
                task_type TEXT NOT NULL CHECK (task_type IN ('scoring', 'non_scoring')),
                sort_order INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                UNIQUE(name, machine_id)
            );

            CREATE TABLE IF NOT EXISTS reservations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subject_name TEXT NOT NULL,
                reservation_type TEXT NOT NULL CHECK (reservation_type IN ('internal', 'external')),
                contact_name TEXT NOT NULL,
                contact_info TEXT NOT NULL,
                reserve_date TEXT NOT NULL,
                slot_code TEXT NOT NULL,
                task_id INTEGER NOT NULL REFERENCES tasks(id),
                machine_id INTEGER NOT NULL REFERENCES machines(id),
                quantity INTEGER NOT NULL CHECK (quantity > 0),
                anonymous INTEGER NOT NULL DEFAULT 0,
                anonymous_name TEXT,
                run_id TEXT,
                submission_id TEXT,
                notes TEXT,
                reject_reason TEXT,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_reservations_day_slot
                ON reservations(reserve_date, slot_code, status);
            CREATE INDEX IF NOT EXISTS idx_reservations_task_slot
                ON reservations(task_id, reserve_date, slot_code, status);
            """
        )

        for name, capacity in DEFAULT_MACHINES:
            conn.execute(
                "INSERT INTO machines(name, capacity) VALUES(?, ?) "
                "ON CONFLICT(name) DO UPDATE SET capacity=excluded.capacity, enabled=1",
                (name, capacity),
            )

        machines = {row["name"]: row["id"] for row in conn.execute("SELECT id, name FROM machines")}
        for task_name, machine_name, task_type, sort_order in TASKS:
            conn.execute(
                """
                INSERT INTO tasks(name, machine_id, task_type, sort_order)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(name, machine_id) DO UPDATE SET
                    task_type=excluded.task_type,
                    sort_order=excluded.sort_order,
                    enabled=1
                """,
                (task_name, machines[machine_name], task_type, sort_order),
            )
        conn.commit()


def fetch_all(sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    with closing(db()) as conn:
        return conn.execute(sql, params).fetchall()


def fetch_one(sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
    with closing(db()) as conn:
        return conn.execute(sql, params).fetchone()


def execute(sql: str, params: tuple[Any, ...] = ()) -> int:
    with closing(db()) as conn:
        cur = conn.execute(sql, params)
        conn.commit()
        return int(cur.lastrowid or 0)


def e(value: Any) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def today_iso() -> str:
    return date.today().isoformat()


def tomorrow_iso() -> str:
    return (date.today() + timedelta(days=1)).isoformat()


def parse_form(environ: dict[str, Any]) -> dict[str, str]:
    size = int(environ.get("CONTENT_LENGTH") or 0)
    raw = environ["wsgi.input"].read(size).decode("utf-8") if size else ""
    data = parse_qs(raw, keep_blank_values=True)
    return {key: values[0].strip() for key, values in data.items()}


def qs(environ: dict[str, Any]) -> dict[str, str]:
    parsed = parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True)
    return {key: values[0].strip() for key, values in parsed.items()}


def redirect(start_response, location: str):
    start_response("303 See Other", [("Location", location)])
    return [b""]


def page(start_response, body: str, status: str = "200 OK"):
    content = body.encode("utf-8")
    start_response(
        status,
        [("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(content)))],
    )
    return [content]


def not_found(start_response):
    return page(start_response, layout("未找到", "<h2>页面不存在</h2>"), "404 Not Found")


def slot_label(slot_code: str) -> str:
    return next((label for code, label, _ in SLOTS if code == slot_code), slot_code)


def slot_export_label(slot_code: str) -> str:
    return next((label for code, _, label in SLOTS if code == slot_code), slot_code)


def status_badge(status: str) -> str:
    label = STATUS_LABELS.get(status, status)
    return f'<span class="badge {e(status)}">{e(label)}</span>'


def layout(title: str, content: str, message: str = "") -> str:
    message_html = f'<div class="message">{e(message)}</div>' if message else ""
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{e(title)} - RC预约排期系统</title>
  <style>
    :root {{ color-scheme: light; --ink:#17202a; --muted:#667085; --line:#d9dee7; --bg:#f6f7fb; --primary:#2563eb; --danger:#b42318; --ok:#067647; }}
    * {{ box-sizing: border-box; }}
    body {{ margin:0; font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",Arial,sans-serif; color:var(--ink); background:var(--bg); }}
    header {{ background:#fff; border-bottom:1px solid var(--line); padding:14px 22px; display:flex; align-items:center; justify-content:space-between; gap:16px; position:sticky; top:0; z-index:2; }}
    h1 {{ margin:0; font-size:18px; }}
    h2 {{ margin:0 0 14px; font-size:18px; }}
    h3 {{ margin:20px 0 10px; font-size:15px; }}
    nav a {{ color:var(--primary); text-decoration:none; margin-left:14px; font-weight:600; }}
    main {{ max-width:1280px; margin:0 auto; padding:22px; }}
    section, .panel {{ background:#fff; border:1px solid var(--line); border-radius:8px; padding:18px; margin-bottom:18px; }}
    form.grid {{ display:grid; grid-template-columns:repeat(4,minmax(150px,1fr)); gap:12px; align-items:end; }}
    label {{ display:block; color:var(--muted); font-size:12px; font-weight:700; margin-bottom:5px; }}
    input, select, textarea {{ width:100%; min-height:36px; border:1px solid #cbd5e1; border-radius:6px; padding:7px 9px; font:inherit; background:#fff; }}
    textarea {{ min-height:76px; resize:vertical; }}
    button, .button {{ display:inline-flex; align-items:center; justify-content:center; min-height:34px; padding:7px 12px; border-radius:6px; border:1px solid var(--primary); background:var(--primary); color:#fff; text-decoration:none; font-weight:700; cursor:pointer; }}
    button.secondary, .button.secondary {{ background:#fff; color:var(--primary); }}
    button.danger {{ background:var(--danger); border-color:var(--danger); }}
    table {{ width:100%; border-collapse:collapse; background:#fff; }}
    th, td {{ border:1px solid var(--line); padding:8px; text-align:left; vertical-align:top; }}
    th {{ background:#eef2f7; font-weight:800; }}
    .small {{ color:var(--muted); font-size:12px; }}
    .message {{ border:1px solid #b2ddff; background:#eff8ff; padding:10px 12px; border-radius:8px; margin-bottom:16px; }}
    .badge {{ display:inline-block; padding:2px 7px; border-radius:999px; background:#eef2f7; font-size:12px; font-weight:800; }}
    .badge.confirmed {{ background:#dcfae6; color:var(--ok); }}
    .badge.pending {{ background:#fff4cc; color:#8a6116; }}
    .badge.rejected, .badge.cancelled {{ background:#fee4e2; color:var(--danger); }}
    .actions {{ display:flex; gap:8px; flex-wrap:wrap; }}
    .nowrap {{ white-space:nowrap; }}
    .stats {{ display:grid; grid-template-columns:repeat(4,1fr); gap:12px; }}
    .stat {{ background:#fff; border:1px solid var(--line); border-radius:8px; padding:14px; }}
    .stat strong {{ display:block; font-size:22px; }}
    @media (max-width:900px) {{ form.grid, .stats {{ grid-template-columns:1fr; }} header {{ align-items:flex-start; flex-direction:column; }} nav a {{ margin:0 12px 0 0; }} }}
  </style>
</head>
<body>
  <header>
    <h1>RC预约排期系统</h1>
    <nav><a href="/">预约</a><a href="/admin">管理</a><a href="/schedule">日排期</a><a href="/settings">资源配置</a></nav>
  </header>
  <main>{message_html}{content}</main>
</body>
</html>"""


def reservation_query(where: str = "1=1", params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
    return fetch_all(
        f"""
        SELECT r.*, t.name AS task_name, t.task_type, m.name AS machine_name, m.capacity
        FROM reservations r
        JOIN tasks t ON r.task_id = t.id
        JOIN machines m ON r.machine_id = m.id
        WHERE {where}
        ORDER BY r.reserve_date DESC, r.slot_code, t.sort_order, r.id DESC
        """,
        params,
    )


def task_options(selected: str = "") -> str:
    rows = fetch_all(
        """
        SELECT t.id, t.name, t.task_type, m.name AS machine_name
        FROM tasks t JOIN machines m ON t.machine_id = m.id
        WHERE t.enabled=1 AND m.enabled=1
        ORDER BY t.sort_order
        """
    )
    return "".join(
        f'<option value="{row["id"]}" {"selected" if str(row["id"]) == selected else ""}>'
        f'{e(row["name"])} / {e(row["machine_name"])} / {"记分" if row["task_type"] == "scoring" else "非计分"}</option>'
        for row in rows
    )


def slot_options(selected: str = "") -> str:
    return "".join(
        f'<option value="{e(code)}" {"selected" if code == selected else ""}>{e(label)}</option>'
        for code, label, _ in SLOTS
    )


def display_name(row: sqlite3.Row) -> str:
    if row["anonymous"]:
        return row["anonymous_name"] or "匿名资源"
    return row["subject_name"]


def reservation_cell(row: sqlite3.Row) -> str:
    lines = [f'{display_name(row)}+{row["quantity"]}台']
    if row["run_id"]:
        lines.append(f'RunId: {row["run_id"]}')
    if row["submission_id"]:
        lines.append(f'SubmissionId: {row["submission_id"]}')
    return "<br>".join(e(line) for line in lines)


def dashboard_stats() -> dict[str, int]:
    rows = fetch_all(
        "SELECT status, COUNT(*) AS total FROM reservations GROUP BY status"
    )
    data = {row["status"]: row["total"] for row in rows}
    return {
        "pending": data.get(STATUS_PENDING, 0),
        "confirmed": data.get(STATUS_CONFIRMED, 0),
        "cancelled": data.get(STATUS_CANCELLED, 0),
        "rejected": data.get(STATUS_REJECTED, 0),
    }


def index_page(environ, start_response):
    params = qs(environ)
    message = params.get("msg", "")
    task_id = params.get("task_id", "")
    reserve_date = params.get("date", tomorrow_iso())
    body = f"""
    <section>
      <h2>创建预约</h2>
      <form class="grid" method="post" action="/reservations/create">
        <div><label>预约主体</label><input name="subject_name" required placeholder="团队/客户名称"></div>
        <div><label>预约类型</label><select name="reservation_type"><option value="internal">内部</option><option value="external">外部</option></select></div>
        <div><label>联系人</label><input name="contact_name" required></div>
        <div><label>联系方式</label><input name="contact_info" required></div>
        <div><label>预约日期</label><input type="date" name="reserve_date" value="{e(reserve_date)}" min="{tomorrow_iso()}" required></div>
        <div><label>时段</label><select name="slot_code">{slot_options()}</select></div>
        <div><label>任务 / 机型</label><select name="task_id">{task_options(task_id)}</select></div>
        <div><label>台数</label><input type="number" name="quantity" value="1" min="1" required></div>
        <div><label>匿名展示</label><select name="anonymous"><option value="0">否</option><option value="1">是</option></select></div>
        <div><label>匿名名</label><input name="anonymous_name" placeholder="如 匿名客户A"></div>
        <div><label>RunId</label><input name="run_id"></div>
        <div><label>SubmissionId</label><input name="submission_id"></div>
        <div style="grid-column:1/-1"><label>备注</label><textarea name="notes"></textarea></div>
        <div><button type="submit">提交预约</button></div>
      </form>
      <p class="small">规则：默认 T+1 起约；固定四个时段；确认时按“任务 + 机型 + 时段 + 台数”校验容量；外部预约确认前必须填写 RunId 和 SubmissionId。</p>
    </section>
    {reservation_table(reservation_query("r.status != ?", (STATUS_CANCELLED,)), show_actions=False)}
    """
    return page(start_response, layout("预约", body, message))


def admin_page(environ, start_response):
    params = qs(environ)
    status = params.get("status", "")
    message = params.get("msg", "")
    if status:
        rows = reservation_query("r.status = ?", (status,))
    else:
        rows = reservation_query()
    stats = dashboard_stats()
    filter_links = " ".join(
        f'<a class="button secondary" href="/admin?status={e(code)}">{e(label)}</a>'
        for code, label in STATUS_LABELS.items()
    )
    body = f"""
    <div class="stats">
      <div class="stat"><span>待确认</span><strong>{stats['pending']}</strong></div>
      <div class="stat"><span>已确认</span><strong>{stats['confirmed']}</strong></div>
      <div class="stat"><span>已取消</span><strong>{stats['cancelled']}</strong></div>
      <div class="stat"><span>已驳回</span><strong>{stats['rejected']}</strong></div>
    </div>
    <section><div class="actions"><a class="button secondary" href="/admin">全部</a>{filter_links}</div></section>
    {reservation_table(rows, show_actions=True)}
    """
    return page(start_response, layout("管理", body, message))


def reservation_table(rows: list[sqlite3.Row], show_actions: bool) -> str:
    trs = []
    for row in rows:
        actions = ""
        if show_actions:
            actions = f"""
            <td class="nowrap">
              <form method="post" action="/reservations/{row['id']}/confirm" style="display:inline"><button type="submit">确认</button></form>
              <form method="post" action="/reservations/{row['id']}/reject" style="display:inline"><button class="secondary" type="submit">驳回</button></form>
              <form method="post" action="/reservations/{row['id']}/cancel" style="display:inline"><button class="danger" type="submit">取消</button></form>
            </td>"""
        trs.append(
            f"""
            <tr>
              <td>{row['id']}</td><td>{status_badge(row['status'])}</td>
              <td>{e(row['reserve_date'])}<br><span class="small">{e(slot_label(row['slot_code']))}</span></td>
              <td>{e(display_name(row))}<br><span class="small">真实：{e(row['subject_name'])}</span></td>
              <td>{e(row['task_name'])}<br><span class="small">{e(row['machine_name'])} / {"记分" if row['task_type'] == 'scoring' else "非计分"}</span></td>
              <td>{row['quantity']} 台</td>
              <td>{e(row['run_id'])}<br><span class="small">{e(row['submission_id'])}</span></td>
              <td>{e(row['contact_name'])}<br><span class="small">{e(row['contact_info'])}</span></td>
              <td>{e(row['notes'])}</td>
              {actions}
            </tr>
            """
        )
    action_head = "<th>操作</th>" if show_actions else ""
    empty = '<tr><td colspan="10" class="small">暂无预约</td></tr>' if not trs else ""
    return f"""
    <section>
      <h2>预约列表</h2>
      <table>
        <thead><tr><th>ID</th><th>状态</th><th>日期/时段</th><th>主体</th><th>任务/机型</th><th>台数</th><th>执行记录</th><th>联系人</th><th>备注</th>{action_head}</tr></thead>
        <tbody>{''.join(trs)}{empty}</tbody>
      </table>
    </section>
    """


def validate_reservation(data: dict[str, str], allow_urgent: bool = False) -> tuple[bool, str, sqlite3.Row | None]:
    required = ["subject_name", "reservation_type", "contact_name", "contact_info", "reserve_date", "slot_code", "task_id", "quantity"]
    for key in required:
        if not data.get(key):
            return False, f"缺少必填字段：{key}", None

    try:
        reserve_day = datetime.strptime(data["reserve_date"], "%Y-%m-%d").date()
    except ValueError:
        return False, "预约日期格式不正确", None

    if not allow_urgent and reserve_day <= date.today():
        return False, "预约日期不满足 T+1 规则", None

    if data["slot_code"] not in {code for code, _, _ in SLOTS}:
        return False, "时段非法", None

    try:
        quantity = int(data["quantity"])
    except ValueError:
        return False, "台数必须是正整数", None
    if quantity <= 0:
        return False, "台数必须是正整数", None

    task = fetch_one(
        """
        SELECT t.*, m.name AS machine_name, m.capacity
        FROM tasks t JOIN machines m ON t.machine_id = m.id
        WHERE t.id=? AND t.enabled=1 AND m.enabled=1
        """,
        (int(data["task_id"]),),
    )
    if not task:
        return False, "任务不存在或未启用", None

    if quantity > task["capacity"]:
        return False, f"台数超过机型 {task['machine_name']} 容量 {task['capacity']}", task

    return True, "", task


def used_capacity(machine_id: int, reserve_date: str, slot_code: str, exclude_id: int | None = None) -> int:
    sql = """
        SELECT COALESCE(SUM(quantity), 0) AS used
        FROM reservations
        WHERE machine_id=? AND reserve_date=? AND slot_code=? AND status=?
    """
    params: tuple[Any, ...] = (machine_id, reserve_date, slot_code, STATUS_CONFIRMED)
    if exclude_id is not None:
        sql += " AND id != ?"
        params += (exclude_id,)
    row = fetch_one(sql, params)
    return int(row["used"] if row else 0)


def task_confirmed_count(task_id: int, reserve_date: str, slot_code: str, exclude_id: int | None = None) -> int:
    sql = """
        SELECT COUNT(*) AS total
        FROM reservations
        WHERE task_id=? AND reserve_date=? AND slot_code=? AND status=?
    """
    params: tuple[Any, ...] = (task_id, reserve_date, slot_code, STATUS_CONFIRMED)
    if exclude_id is not None:
        sql += " AND id != ?"
        params += (exclude_id,)
    row = fetch_one(sql, params)
    return int(row["total"] if row else 0)


def scoring_subject_has_other_slot(row: sqlite3.Row) -> bool:
    conflict = fetch_one(
        """
        SELECT r.id
        FROM reservations r JOIN tasks t ON r.task_id=t.id
        WHERE r.subject_name=? AND r.reserve_date=? AND r.slot_code=?
          AND r.status=? AND t.task_type='scoring' AND r.id != ?
        LIMIT 1
        """,
        (row["subject_name"], row["reserve_date"], row["slot_code"], STATUS_CONFIRMED, row["id"]),
    )
    return conflict is not None


def can_confirm(row: sqlite3.Row) -> tuple[bool, str]:
    if row["status"] != STATUS_PENDING:
        return False, "只有待确认预约可以确认"
    if row["reservation_type"] == "external" and (not row["run_id"] or not row["submission_id"]):
        return False, "外部预约确认前必须填写 RunId 和 SubmissionId"

    if task_confirmed_count(row["task_id"], row["reserve_date"], row["slot_code"], row["id"]) > 0:
        return False, "同一任务、同一时段已有确认预约"

    used = used_capacity(row["machine_id"], row["reserve_date"], row["slot_code"], row["id"])
    if used + row["quantity"] > row["capacity"]:
        return False, f"资源不足：已占用 {used} 台，容量 {row['capacity']} 台，本预约需要 {row['quantity']} 台"

    if row["task_type"] == "scoring" and scoring_subject_has_other_slot(row):
        return False, "记分任务同一主体同一时段需串行，不可并行插入多个记分任务"

    return True, ""


def create_reservation(environ, start_response):
    data = parse_form(environ)
    ok, message, task = validate_reservation(data)
    if not ok or not task:
        return redirect(start_response, f"/?msg={quote(message)}")

    now = datetime.now().isoformat(timespec="seconds")
    execute(
        """
        INSERT INTO reservations(
            subject_name, reservation_type, contact_name, contact_info, reserve_date,
            slot_code, task_id, machine_id, quantity, anonymous, anonymous_name,
            run_id, submission_id, notes, status, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            data["subject_name"],
            data["reservation_type"],
            data["contact_name"],
            data["contact_info"],
            data["reserve_date"],
            data["slot_code"],
            int(data["task_id"]),
            task["machine_id"],
            int(data["quantity"]),
            1 if data.get("anonymous") == "1" else 0,
            data.get("anonymous_name") or None,
            data.get("run_id") or None,
            data.get("submission_id") or None,
            data.get("notes") or None,
            STATUS_PENDING,
            now,
            now,
        ),
    )
    return redirect(start_response, "/?msg=" + quote("预约已提交，等待管理员确认"))


def update_status(reservation_id: int, status: str, reason: str = "") -> tuple[bool, str]:
    rows = reservation_query("r.id=?", (reservation_id,))
    if not rows:
        return False, "预约不存在"
    row = rows[0]
    if status == STATUS_CONFIRMED:
        ok, message = can_confirm(row)
        if not ok:
            return False, message

    execute(
        "UPDATE reservations SET status=?, reject_reason=?, updated_at=? WHERE id=?",
        (status, reason or None, datetime.now().isoformat(timespec="seconds"), reservation_id),
    )
    return True, f"预约 {reservation_id} 已更新为 {STATUS_LABELS.get(status, status)}"


def reservation_action(environ, start_response, reservation_id: int, action: str):
    target = {
        "confirm": STATUS_CONFIRMED,
        "reject": STATUS_REJECTED,
        "cancel": STATUS_CANCELLED,
        "complete": STATUS_COMPLETED,
    }.get(action)
    if not target:
        return not_found(start_response)
    ok, message = update_status(reservation_id, target)
    prefix = "" if ok else "操作失败："
    return redirect(start_response, "/admin?msg=" + quote(prefix + message))


def schedule_page(environ, start_response):
    params = qs(environ)
    reserve_date = params.get("date", today_iso())
    rows = reservation_query("r.reserve_date=? AND r.status=?", (reserve_date, STATUS_CONFIRMED))
    index = {(row["task_id"], row["slot_code"]): row for row in rows}
    tasks = fetch_all(
        """
        SELECT t.id, t.name, m.name AS machine_name
        FROM tasks t JOIN machines m ON t.machine_id=m.id
        WHERE t.enabled=1 AND m.enabled=1
        ORDER BY t.sort_order
        """
    )
    body_rows = []
    for task in tasks:
        cells = []
        for code, _, _ in SLOTS:
            row = index.get((task["id"], code))
            cells.append(f"<td>{reservation_cell(row) if row else ''}</td>")
        body_rows.append(f"<tr><td>{e(task['name'])}</td><td>{e(task['machine_name'])}</td>{''.join(cells)}</tr>")
    body = f"""
    <section>
      <h2>日排期表</h2>
      <form class="grid" method="get" action="/schedule">
        <div><label>日期</label><input type="date" name="date" value="{e(reserve_date)}"></div>
        <div><button type="submit">查看</button></div>
        <div><a class="button secondary" href="/export?date={e(reserve_date)}">导出 Excel</a></div>
      </form>
    </section>
    <section>
      <table>
        <thead><tr><th>任务</th><th>机型</th>{''.join(f'<th>{e(label)}</th>' for _, _, label in SLOTS)}</tr></thead>
        <tbody>{''.join(body_rows)}</tbody>
      </table>
    </section>
    """
    return page(start_response, layout("日排期", body, params.get("msg", "")))


def settings_page(environ, start_response):
    machines = fetch_all("SELECT * FROM machines ORDER BY name")
    tasks = fetch_all(
        """
        SELECT t.*, m.name AS machine_name
        FROM tasks t JOIN machines m ON t.machine_id=m.id
        ORDER BY t.sort_order
        """
    )
    machine_rows = "".join(
        f"<tr><td>{e(row['name'])}</td><td>{row['capacity']}</td><td>{'启用' if row['enabled'] else '停用'}</td></tr>"
        for row in machines
    )
    task_rows = "".join(
        f"<tr><td>{row['sort_order']}</td><td>{e(row['name'])}</td><td>{e(row['machine_name'])}</td><td>{'记分任务' if row['task_type'] == 'scoring' else '非计分任务'}</td></tr>"
        for row in tasks
    )
    body = f"""
    <section><h2>资源池</h2><table><thead><tr><th>机型</th><th>容量</th><th>状态</th></tr></thead><tbody>{machine_rows}</tbody></table></section>
    <section><h2>任务清单</h2><table><thead><tr><th>顺序</th><th>任务</th><th>机型</th><th>类型</th></tr></thead><tbody>{task_rows}</tbody></table></section>
    """
    return page(start_response, layout("资源配置", body))


def weekday_title(target: date) -> str:
    names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
    return f"{names[target.weekday()]}（{target.strftime('%m%d')}）"


def export_text(row: sqlite3.Row) -> str:
    lines = [f'{display_name(row)}+{row["quantity"]}台']
    if row["run_id"]:
        lines.append("RunId:")
        lines.append(str(row["run_id"]))
    if row["submission_id"]:
        lines.append("SubmissionId:")
        lines.append(str(row["submission_id"]))
    return "\n".join(lines)


def build_workbook(reserve_date: str):
    if Workbook is None or load_workbook is None:
        raise RuntimeError("缺少 openpyxl，请先运行：python -m pip install openpyxl")

    target = datetime.strptime(reserve_date, "%Y-%m-%d").date()
    if TEMPLATE_PATH.exists():
        wb = load_workbook(TEMPLATE_PATH)
        ws = wb.active
        for row in ws.iter_rows(min_row=3, max_row=ws.max_row, min_col=3, max_col=6):
            for cell in row:
                cell.value = None
    else:
        wb = Workbook()
        ws = wb.active
        ws.title = "预约表"
        ws.merge_cells("C1:F1")
        ws.append([None, None, weekday_title(target), None, None, None])
        ws.append(["任务", "机型", "10～12", "1～3", "3～5", "5～7"])
        for task_name, machine_name, _, _ in TASKS:
            ws.append([task_name, machine_name, None, None, None, None])
        style_sheet(ws)

    ws.cell(row=1, column=3, value=weekday_title(target))
    rows = reservation_query("r.reserve_date=? AND r.status=?", (reserve_date, STATUS_CONFIRMED))
    by_key = {(row["task_name"], row["machine_name"], slot_export_label(row["slot_code"])): row for row in rows}
    slot_col = {label: idx for idx, (_, _, label) in enumerate(SLOTS, start=3)}
    for excel_row in range(3, ws.max_row + 1):
        task_name = ws.cell(excel_row, 1).value
        machine_name = ws.cell(excel_row, 2).value
        if not task_name or not machine_name:
            continue
        for label, col in slot_col.items():
            row = by_key.get((task_name, machine_name, label))
            if row:
                cell = ws.cell(excel_row, col, export_text(row))
                cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    return wb


def style_sheet(ws) -> None:
    header_fill = PatternFill("solid", fgColor="D9EAF7")
    task_fill = PatternFill("solid", fgColor="F3F6FA")
    thin = Side(style="thin", color="C9D2DF")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row, min_col=1, max_col=6):
        for cell in row:
            cell.border = border
            cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center")
    for cell in ws[1] + ws[2]:
        cell.font = Font(bold=True)
        cell.fill = header_fill
    for row in range(3, ws.max_row + 1):
        ws.cell(row, 1).fill = task_fill
        ws.cell(row, 2).fill = task_fill
    widths = [22, 12, 24, 24, 24, 24]
    for col, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width
    ws.freeze_panes = "C3"


def export_page(environ, start_response):
    params = qs(environ)
    reserve_date = params.get("date", today_iso())
    try:
        datetime.strptime(reserve_date, "%Y-%m-%d")
        wb = build_workbook(reserve_date)
    except Exception as exc:
        return redirect(start_response, "/schedule?msg=" + quote(f"导出失败：{exc}"))

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{reserve_date.replace('-', '')}_预约表_内外部.xlsx"
    path = EXPORT_DIR / filename
    wb.save(path)
    content = path.read_bytes()
    encoded_name = quote(filename)
    start_response(
        "200 OK",
        [
            ("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
            ("Content-Disposition", f"attachment; filename*=UTF-8''{encoded_name}"),
            ("Content-Length", str(len(content))),
        ],
    )
    return [content]


def app(environ, start_response):
    method = environ["REQUEST_METHOD"]
    path = unquote_plus(urlparse(environ.get("PATH_INFO", "/")).path)
    if method == "GET" and path == "/":
        return index_page(environ, start_response)
    if method == "GET" and path == "/admin":
        return admin_page(environ, start_response)
    if method == "GET" and path == "/schedule":
        return schedule_page(environ, start_response)
    if method == "GET" and path == "/settings":
        return settings_page(environ, start_response)
    if method == "GET" and path == "/export":
        return export_page(environ, start_response)
    if method == "POST" and path == "/reservations/create":
        return create_reservation(environ, start_response)

    if method == "POST" and path.startswith("/reservations/"):
        parts = path.strip("/").split("/")
        if len(parts) == 3 and parts[0] == "reservations" and parts[1].isdigit():
            return reservation_action(environ, start_response, int(parts[1]), parts[2])

    return not_found(start_response)


def main() -> None:
    init_db()
    host = os.getenv("RC_HOST", "127.0.0.1")
    port = int(os.getenv("RC_PORT", "5000"))
    print(f"RC reservation app running at http://{host}:{port}")
    print(f"Database: {DB_PATH}")
    if TEMPLATE_PATH.exists():
        print(f"Excel template: {TEMPLATE_PATH}")
    else:
        print("Excel template not found; exports will use the built-in sheet layout.")
    with make_server(host, port, app) as server:
        server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
