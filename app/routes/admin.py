from functools import wraps
from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_user, logout_user, login_required, current_user
from app.extensions import db
from app.models import AdminUser, Team, Task, Machine, Reservation

bp = Blueprint("admin", __name__, url_prefix="/admin")


def admin_required(f):
    @wraps(f)
    @login_required
    def decorated(*args, **kwargs):
        return f(*args, **kwargs)
    return decorated


# ── Auth ────────────────────────────────────────────────────────────────────

@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("admin.dashboard"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        admin = AdminUser.query.filter_by(username=username).first()
        if admin and admin.check_password(password):
            login_user(admin)
            return redirect(url_for("admin.dashboard"))
        flash("用户名或密码错误", "danger")
    return render_template("admin/login.html")


@bp.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("admin.login"))


# ── Dashboard ───────────────────────────────────────────────────────────────

@bp.route("/")
@admin_required
def dashboard():
    from datetime import datetime, timedelta, date, timezone
    from collections import defaultdict

    total_teams = Team.query.count()
    total_reservations = Reservation.query.filter_by(status="confirmed").count()
    total_tasks = Task.query.count()
    machines = Machine.query.all()
    recent_reservations = (
        Reservation.query.filter_by(status="confirmed")
        .order_by(Reservation.created_at.desc())
        .limit(10)
        .all()
    )

    week_offset = request.args.get("week", 0, type=int)
    today = date.today()
    tomorrow = today + timedelta(days=1)
    monday = today - timedelta(days=today.weekday())
    if today.weekday() >= 5:
        monday += timedelta(weeks=1)
    monday += timedelta(weeks=week_offset)
    week_days = [monday + timedelta(days=i) for i in range(5)]
    from app.routes.reservation import SPECIAL_WORKDAYS, HOLIDAYS, DEADLINE, TIME_SLOTS as _TIME_SLOTS
    saturday = monday + timedelta(days=5)
    if saturday in SPECIAL_WORKDAYS:
        week_days.append(saturday)

    start_dt = datetime.combine(week_days[0], datetime.min.time())
    end_dt   = datetime.combine(week_days[-1], datetime.max.time())

    all_week_res = (
        Reservation.query.filter_by(status="confirmed")
        .filter(Reservation.start_time >= start_dt, Reservation.start_time <= end_dt)
        .all()
    )
    admin_res_map = defaultdict(list)
    for r in all_week_res:
        admin_res_map[(r.start_time.date(), r.start_time.hour)].append(r)
    for key in admin_res_map:
        admin_res_map[key].sort(key=lambda r: (r.task.order_num, r.team.name))

    # 按日期聚合当天有预约的队伍（供导出下拉框使用）
    _date_team_seen = {}
    for r in all_week_res:
        d = r.start_time.strftime('%Y-%m-%d')
        if d not in _date_team_seen:
            _date_team_seen[d] = {}
        _date_team_seen[d][r.team_id] = r.team.name
    date_team_map = {
        d: sorted([{"id": tid, "name": name} for tid, name in teams.items()],
                  key=lambda x: x["name"])
        for d, teams in _date_team_seen.items()
    }

    time_slots = [10, 13, 15, 17]
    all_tasks = sorted(Task.query.all(), key=lambda t: t.order_num)
    all_teams = Team.query.filter_by(is_active=True).order_by(Team.name).all()
    booked_teams = (
        Team.query
        .join(Reservation, Reservation.team_id == Team.id)
        .filter(Reservation.status == "confirmed")
        .order_by(Team.name)
        .distinct()
        .all()
    )

    def _day_stats(target_date):
        d_start = datetime.combine(target_date, datetime.min.time())
        d_end = datetime.combine(target_date, datetime.max.time())
        day_res = Reservation.query.filter_by(status="confirmed").filter(
            Reservation.start_time >= d_start, Reservation.start_time <= d_end
        ).all()
        teams_set = set(r.team_id for r in day_res)
        return {
            "team_count": len(teams_set),
            "total": len(day_res),
        }

    today_stats = _day_stats(today)
    tomorrow_stats = _day_stats(tomorrow)

    # ── 队伍配额统计 ────────────────────────────────────────────────────────
    all_teams_quota = []
    for team in Team.query.order_by(Team.name).all():
        used = team.get_used_quota()
        remaining = team.get_remaining_quota()
        all_teams_quota.append({
            "team": team,
            "used": used,
            "remaining": remaining,
            "total": team.total_quota,
        })
    total_remaining_quota = sum(q["remaining"] for q in all_teams_quota)

    # ── 截止 5/25 19:00 剩余评测时段数 ────────────────────────────────────
    BEIJING_TZ = timezone(timedelta(hours=8))
    now_bj = datetime.now(BEIJING_TZ).replace(tzinfo=None)  # naive beijing time

    def _is_valid_day(d):
        if d in SPECIAL_WORKDAYS:
            return True
        return d.weekday() < 5 and d not in HOLIDAYS

    remaining_slots_total = 0
    cur = today
    while cur <= DEADLINE:
        if _is_valid_day(cur):
            for h in _TIME_SLOTS:
                slot_dt = datetime(cur.year, cur.month, cur.day, h, 0, 0)
                if slot_dt > now_bj:
                    remaining_slots_total += 1
        cur += timedelta(days=1)

    # 未来时段中已确认的预约数
    deadline_end = datetime(DEADLINE.year, DEADLINE.month, DEADLINE.day, 19, 0, 0)
    booked_in_future = Reservation.query.filter(
        Reservation.status == "confirmed",
        Reservation.start_time > now_bj,
        Reservation.start_time <= deadline_end,
    ).count()

    slot_gap = remaining_slots_total - booked_in_future

    return render_template(
        "admin/dashboard.html",
        total_teams=total_teams,
        total_reservations=total_reservations,
        total_tasks=total_tasks,
        machines=machines,
        recent_reservations=recent_reservations,
        week_days=week_days,
        week_offset=week_offset,
        time_slots=time_slots,
        admin_res_map=admin_res_map,
        all_tasks=all_tasks,
        all_teams=all_teams,
        booked_teams=booked_teams,
        date_team_map=date_team_map,
        tomorrow=tomorrow,
        today=today,
        today_stats=today_stats,
        tomorrow_stats=tomorrow_stats,
        all_teams_quota=all_teams_quota,
        total_remaining_quota=total_remaining_quota,
        remaining_slots_total=remaining_slots_total,
        booked_in_future=booked_in_future,
        slot_gap=slot_gap,
        deadline=DEADLINE,
    )


# ── Teams ────────────────────────────────────────────────────────────────────

@bp.route("/teams")
@admin_required
def teams():
    teams = Team.query.order_by(Team.created_at.desc()).all()
    return render_template("admin/teams.html", teams=teams)


@bp.route("/teams/new", methods=["GET", "POST"])
@admin_required
def team_create():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        token = request.form.get("token", "").strip() or Team.generate_token()
        if Team.query.filter_by(name=name).first():
            flash("队伍名已存在", "danger")
        elif Team.query.filter_by(token=token).first():
            flash("Token 已被使用", "danger")
        else:
            team = Team(name=name, token=token)
            db.session.add(team)
            db.session.commit()
            flash(f"队伍「{name}」已创建", "success")
            return redirect(url_for("admin.teams"))
    new_token = Team.generate_token()
    return render_template("admin/team_form.html", team=None, suggested_token=new_token)


@bp.route("/teams/<int:team_id>/edit", methods=["GET", "POST"])
@admin_required
def team_edit(team_id):
    team = Team.query.get_or_404(team_id)
    if request.method == "POST":
        team.name = request.form.get("name", "").strip()
        token = request.form.get("token", "").strip()
        if token and token != team.token:
            if Team.query.filter_by(token=token).first():
                flash("Token 已被使用", "danger")
                return render_template(
                    "admin/team_form.html", team=team, suggested_token=token
                )
            team.token = token
        team.is_active = "is_active" in request.form
        db.session.commit()
        flash("队伍信息已更新", "success")
        return redirect(url_for("admin.teams"))
    return render_template("admin/team_form.html", team=team, suggested_token=team.token)


@bp.route("/teams/<int:team_id>/delete", methods=["POST"])
@admin_required
def team_delete(team_id):
    team = Team.query.get_or_404(team_id)
    db.session.delete(team)
    db.session.commit()
    flash("队伍已删除", "success")
    return redirect(url_for("admin.teams"))


# ── Reservations ─────────────────────────────────────────────────────────────

@bp.route("/reservations")
@admin_required
def reservations():
    from datetime import datetime
    team_id = request.args.get("team_id", type=int)
    task_id = request.args.get("task_id", type=int)
    machine_id = request.args.get("machine_id", type=int)
    date_str = request.args.get("date", "").strip()

    q = Reservation.query
    if team_id:
        q = q.filter_by(team_id=team_id)
    if task_id:
        q = q.filter_by(task_id=task_id)
    if machine_id:
        q = q.join(Task).filter(Task.machine_id == machine_id)
    if date_str:
        try:
            filter_date = datetime.strptime(date_str, "%Y-%m-%d").date()
            day_start = datetime.combine(filter_date, datetime.min.time())
            day_end   = datetime.combine(filter_date, datetime.max.time())
            q = q.filter(Reservation.start_time >= day_start, Reservation.start_time <= day_end)
        except ValueError:
            date_str = ""

    reservations = q.order_by(Reservation.start_time.asc()).all()
    teams = Team.query.order_by(Team.name).all()
    active_teams = Team.query.filter_by(is_active=True).order_by(Team.name).all()
    tasks = Task.query.order_by(Task.order_num).all()
    machines = Machine.query.all()
    time_slots = [10, 13, 15, 17]
    return render_template(
        "admin/reservations.html",
        reservations=reservations,
        teams=teams,
        active_teams=active_teams,
        tasks=tasks,
        machines=machines,
        time_slots=time_slots,
        sel_team_id=team_id,
        sel_task_id=task_id,
        sel_machine_id=machine_id,
        sel_date=date_str,
    )


@bp.route("/reservations/new", methods=["POST"])
@admin_required
def reservation_create():
    from datetime import datetime
    team_id = request.form.get("team_id", type=int)
    task_id = request.form.get("task_id", type=int)
    date_str = request.form.get("date", "").strip()
    hour = request.form.get("hour", type=int)
    notes = request.form.get("notes", "").strip()

    team = Team.query.get(team_id)
    task = Task.query.get(task_id)

    if not team or not task or not date_str or hour is None:
        flash("请填写完整的预约信息", "danger")
        return redirect(url_for("admin.reservations"))

    try:
        start_time = datetime.strptime(f"{date_str} {hour:02d}:00", "%Y-%m-%d %H:%M")
    except ValueError:
        flash("日期或时间格式错误", "danger")
        return redirect(url_for("admin.reservations"))

    # 同一队伍同一时段只能预约一个任务
    existing_slot = Reservation.query.filter_by(
        team_id=team_id, start_time=start_time, status="confirmed"
    ).first()
    if existing_slot:
        flash(f"「{team.name}」该时段已预约了「{existing_slot.task.name}」", "warning")
        return redirect(url_for("admin.reservations"))

    # 配额检查（后台不受机器数量限制，但仍扣除队伍配额）
    if team.get_remaining_quota() <= 0:
        flash(f"「{team.name}」已用尽 6 个配额", "warning")
        return redirect(url_for("admin.reservations"))

    reservation = Reservation(
        team_id=team_id,
        task_id=task_id,
        start_time=start_time,
        notes=notes,
        created_by=f"[管理员] {current_user.username}",
    )
    db.session.add(reservation)
    db.session.commit()
    flash(
        f"预约已创建：{team.name} / {task.name} / {start_time.strftime('%Y-%m-%d %H:00')}",
        "success",
    )
    return redirect(url_for("admin.reservations"))


@bp.route("/reservations/<int:res_id>/edit", methods=["POST"])
@admin_required
def reservation_edit(res_id):
    from datetime import datetime
    res = Reservation.query.get_or_404(res_id)

    team_id = request.form.get("team_id", type=int)
    task_id = request.form.get("task_id", type=int)
    date_str = request.form.get("date", "").strip()
    hour = request.form.get("hour", type=int)
    notes = request.form.get("notes", "").strip()
    status = request.form.get("status", res.status)

    if not team_id or not task_id or not date_str or hour is None:
        flash("请填写完整的预约信息", "danger")
        return redirect(url_for("admin.reservations"))

    team = Team.query.get(team_id)
    task = Task.query.get(task_id)
    if not team or not task:
        flash("队伍或任务不存在", "danger")
        return redirect(url_for("admin.reservations"))

    try:
        new_start_time = datetime.strptime(f"{date_str} {hour:02d}:00", "%Y-%m-%d %H:%M")
    except ValueError:
        flash("日期或时间格式错误", "danger")
        return redirect(url_for("admin.reservations"))

    key_changed = (
        team_id != res.team_id
        or task_id != res.task_id
        or new_start_time != res.start_time
    )

    if key_changed:
        confirmed_conflict = Reservation.query.filter(
            Reservation.id != res_id,
            Reservation.team_id == team_id,
            Reservation.task_id == task_id,
            Reservation.start_time == new_start_time,
            Reservation.status == "confirmed",
        ).first()
        if confirmed_conflict:
            flash(f"「{team.name}」在该时段已有有效预约「{task.name}」", "warning")
            return redirect(url_for("admin.reservations"))

    res.team_id = team_id
    res.task_id = task_id
    res.start_time = new_start_time
    res.notes = notes
    res.status = status

    db.session.commit()
    flash(
        f"预约已更新：{team.name} / {task.name} / {new_start_time.strftime('%Y-%m-%d %H:00')}",
        "success",
    )
    return redirect(url_for("admin.reservations"))


@bp.route("/reservations/<int:res_id>/cancel", methods=["POST"])
@admin_required
def reservation_cancel(res_id):
    res = Reservation.query.get_or_404(res_id)
    res.status = "cancelled"
    db.session.commit()
    flash("预约已取消", "success")
    return redirect(url_for("admin.reservations"))


@bp.route("/reservations/export")
@admin_required
def reservations_export():
    """生成并下载某日预约表 XLS"""
    from datetime import datetime
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter
    from flask import send_file

    date_str = request.args.get("date", "").strip()
    team_id  = request.args.get("team_id", type=int)
    try:
        export_date = datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        flash("请选择有效日期", "warning")
        return redirect(url_for("admin.reservations"))

    TIME_SLOTS = [10, 13, 15, 17]

    day_start = datetime.combine(export_date, datetime.min.time())
    day_end   = datetime.combine(export_date, datetime.max.time())
    q = Reservation.query.filter_by(status="confirmed").filter(
        Reservation.start_time >= day_start, Reservation.start_time <= day_end
    )
    if team_id:
        q = q.filter_by(team_id=team_id)
    day_res = q.all()

    from collections import defaultdict
    res_index = defaultdict(lambda: defaultdict(list))
    for r in day_res:
        res_index[r.task_id][r.start_time.hour].append(r.team.name)

    all_tasks = sorted(Task.query.all(), key=lambda t: t.order_num)

    team_label = ""
    if team_id:
        t = Team.query.get(team_id)
        if t:
            team_label = f"_{t.name}"

    wb = Workbook()
    ws = wb.active
    ws.title = export_date.strftime("%Y-%m-%d")

    header_font    = Font(bold=True, color="FFFFFF", size=11)
    header_fill_t  = PatternFill("solid", fgColor="2D6A4F")
    header_fill_s  = PatternFill("solid", fgColor="1D3557")
    simple_fill    = PatternFill("solid", fgColor="D0EEF5")   # 浅蓝：简单任务
    medium_fill    = PatternFill("solid", fgColor="FFF3CD")   # 浅黄：中等任务
    center_align   = Alignment(horizontal="center", vertical="center", wrap_text=True)
    left_align     = Alignment(horizontal="left",   vertical="center", wrap_text=True)
    thin = Side(style="thin", color="BBBBBB")
    cell_border    = Border(left=thin, right=thin, top=thin, bottom=thin)

    headers = ["任务名称", "难度"] + [f"{h}:00~{h+2}:00" for h in TIME_SLOTS]
    for col, title in enumerate(headers, start=1):
        cell = ws.cell(row=1, column=col, value=title)
        cell.font = header_font
        cell.fill = header_fill_t if col <= 2 else header_fill_s
        cell.alignment = center_align
        cell.border = cell_border

    for row_idx, task in enumerate(all_tasks, start=2):
        difficulty_label = "简单" if task.difficulty == "simple" else "中等"
        ws.cell(row=row_idx, column=1, value=task.name).alignment = left_align
        ws.cell(row=row_idx, column=2, value=difficulty_label).alignment = center_align

        for col_idx, hour in enumerate(TIME_SLOTS, start=3):
            teams = res_index[task.id].get(hour, [])
            ws.cell(row=row_idx, column=col_idx, value="\n".join(teams) if teams else "")
            ws.cell(row=row_idx, column=col_idx).alignment = center_align

        for col in range(1, len(headers) + 1):
            row_fill = simple_fill if task.difficulty == "simple" else medium_fill
            ws.cell(row=row_idx, column=col).fill = row_fill
            ws.cell(row=row_idx, column=col).border = cell_border

    ws.column_dimensions["A"].width = 26
    ws.column_dimensions["B"].width = 8
    for i, _ in enumerate(TIME_SLOTS, start=3):
        ws.column_dimensions[get_column_letter(i)].width = 20
    ws.row_dimensions[1].height = 22
    ws.freeze_panes = "C2"

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"icra_预约表_{export_date.strftime('%Y%m%d')}{team_label}.xlsx"
    return send_file(buf, as_attachment=True, download_name=filename,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ── Machines ─────────────────────────────────────────────────────────────────

@bp.route("/machines")
@admin_required
def machines():
    machines = Machine.query.all()
    return render_template("admin/machines.html", machines=machines)


@bp.route("/machines/new", methods=["GET", "POST"])
@admin_required
def machine_create():
    if request.method == "POST":
        model = request.form.get("model", "").strip()
        count = int(request.form.get("count", 1))
        machine = Machine(
            name=model,
            model=model,
            count=count,
            description=request.form.get("description", "").strip(),
        )
        db.session.add(machine)
        db.session.commit()
        flash("机型已添加", "success")
        return redirect(url_for("admin.machines"))
    return render_template("admin/machine_form.html", machine=None)


@bp.route("/machines/<int:machine_id>/edit", methods=["GET", "POST"])
@admin_required
def machine_edit(machine_id):
    machine = Machine.query.get_or_404(machine_id)
    if request.method == "POST":
        model = request.form.get("model", "").strip()
        machine.name = model
        machine.model = model
        machine.count = int(request.form.get("count", 1))
        machine.description = request.form.get("description", "").strip()
        db.session.commit()
        flash("机型已更新", "success")
        return redirect(url_for("admin.machines"))
    return render_template("admin/machine_form.html", machine=machine)


# ── Tasks ─────────────────────────────────────────────────────────────────────

@bp.route("/tasks")
@admin_required
def tasks():
    tasks = Task.query.order_by(Task.order_num).all()
    machines = Machine.query.all()
    return render_template("admin/tasks.html", tasks=tasks, machines=machines)


@bp.route("/tasks/new", methods=["GET", "POST"])
@admin_required
def task_create():
    machines = Machine.query.all()
    if request.method == "POST":
        task = Task(
            name=request.form.get("name", "").strip(),
            difficulty=request.form.get("difficulty", "simple"),
            machine_id=int(request.form.get("machine_id")),
            description=request.form.get("description", "").strip(),
            order_num=int(request.form.get("order_num", 0)),
        )
        db.session.add(task)
        db.session.commit()
        flash("任务已添加", "success")
        return redirect(url_for("admin.tasks"))
    return render_template("admin/task_form.html", task=None, machines=machines)


@bp.route("/tasks/<int:task_id>/edit", methods=["GET", "POST"])
@admin_required
def task_edit(task_id):
    task = Task.query.get_or_404(task_id)
    machines = Machine.query.all()
    if request.method == "POST":
        task.name = request.form.get("name", "").strip()
        task.difficulty = request.form.get("difficulty", "simple")
        task.machine_id = int(request.form.get("machine_id"))
        task.description = request.form.get("description", "").strip()
        task.order_num = int(request.form.get("order_num", 0))
        db.session.commit()
        flash("任务已更新", "success")
        return redirect(url_for("admin.tasks"))
    return render_template("admin/task_form.html", task=task, machines=machines)


@bp.route("/tasks/<int:task_id>/delete", methods=["POST"])
@admin_required
def task_delete(task_id):
    task = Task.query.get_or_404(task_id)
    db.session.delete(task)
    db.session.commit()
    flash("任务已删除", "success")
    return redirect(url_for("admin.tasks"))
