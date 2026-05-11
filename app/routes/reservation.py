from datetime import datetime, date, timedelta, timezone
import os
import redis as _redis_lib
from flask import Blueprint, render_template, redirect, url_for, flash, request, g
from app.extensions import db, redis_client
from app.models import Task, Reservation, Machine, Team
from app.utils import team_required

BEIJING_TZ = timezone(timedelta(hours=8))

BYPASS_BOOKING_WINDOW = os.getenv("BYPASS_BOOKING_WINDOW", "0") == "1"

bp = Blueprint("reservation", __name__, url_prefix="/reservations")

BOOKING_WINDOW_START = 10
BOOKING_WINDOW_END = 17
MAX_QUOTA = 6

TIME_SLOTS = [10, 13, 15, 17]

# 与参考项目使用不同的锁 key，避免共享 Redis 时冲突
_BOOKING_LOCK_KEY = "rc_reserve_icra:booking_lock"

HOLIDAYS = {date(2026, 5, 1), date(2026, 5, 4), date(2026, 5, 5)}
SPECIAL_WORKDAYS = {date(2026, 5, 9)}
DEADLINE = date(2026, 5, 25)          # 最后可预约的评测日
BOOKING_LAST_DATE = date(2026, 5, 24) # 预约系统最后可用日（T+1 当天截止）


def is_workday(d):
    """判断某日期是否为工作日（含调休，排除节假日）。"""
    if d in SPECIAL_WORKDAYS:
        return True
    return d.weekday() < 5 and d not in HOLIDAYS


def in_booking_window():
    if BYPASS_BOOKING_WINDOW:
        return True
    now = datetime.now(BEIJING_TZ)
    if now.date() > BOOKING_LAST_DATE:
        return False
    tomorrow = now.date() + timedelta(days=1)
    return is_workday(tomorrow) and BOOKING_WINDOW_START <= now.hour < BOOKING_WINDOW_END


def get_week_friday():
    """返回本展示周的最后可预约工作日（含调休周六，不超过 DEADLINE）。"""
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    if today.weekday() >= 5 and today not in SPECIAL_WORKDAYS:
        monday += timedelta(weeks=1)
    friday = monday + timedelta(days=4)
    saturday = monday + timedelta(days=5)
    end = saturday if saturday in SPECIAL_WORKDAYS else friday
    return min(end, DEADLINE)


@bp.route("/")
@team_required
def index():
    return redirect(url_for("main.index"))


@bp.route("/new/<int:task_id>", methods=["GET", "POST"])
@team_required
def create(task_id):
    task = Task.query.get_or_404(task_id)
    machine = task.machine

    if request.method == "POST":
        try:
            start_str = request.form.get("start_time", "")
            start_time = datetime.strptime(start_str, "%Y-%m-%dT%H:%M").replace(
                minute=0, second=0, microsecond=0
            )
        except (ValueError, TypeError):
            flash("时间格式错误", "danger")
            return render_template(
                "reservation/form.html", task=task, machine=machine, team=g.team
            )

        if not in_booking_window():
            flash("当前不在预约窗口，无法预约", "warning")
            return redirect(url_for("main.index"))

        # 获取分布式锁，防止多进程并发超约
        try:
            lock = redis_client.lock(_BOOKING_LOCK_KEY, timeout=10, blocking_timeout=8)
            acquired = lock.acquire(blocking=True)
        except _redis_lib.RedisError:
            flash("系统繁忙，请稍后重试", "warning")
            return redirect(url_for("main.index"))

        if not acquired:
            flash("预约请求繁忙，请稍后重试", "warning")
            return redirect(url_for("main.index"))

        try:
            # 规则 1: 同一队伍在同一时段只能预约一个任务
            existing_in_slot = Reservation.query.filter_by(
                team_id=g.team.id, start_time=start_time, status="confirmed"
            ).first()
            if existing_in_slot:
                flash(
                    f"您的队伍在该时段已预约了「{existing_in_slot.task.name}」任务，同一时段只能预约一个任务",
                    "warning",
                )
                return render_template(
                    "reservation/form.html", task=task, machine=machine, team=g.team
                )

            # 规则 2: 每支队伍只有 6 个配额
            team = Team.query.get(g.team.id)
            if team.get_remaining_quota() <= 0:
                flash("您的队伍已用尽 6 个配额，无法继续预约", "warning")
                return render_template(
                    "reservation/form.html", task=task, machine=machine, team=g.team
                )

            # 规则 3: 同一任务每时段只能一个队伍
            task_booked = Reservation.query.filter_by(
                task_id=task.id,
                start_time=start_time,
                status="confirmed",
            ).count()
            if task_booked > 0:
                flash(f"该时段「{task.name}」已被其他队伍预约，请选择其他时间", "danger")
                return redirect(url_for("main.index"))

            # 清除本队同一时段的已取消记录，避免 unique constraint 冲突
            # 必须先 flush 删除操作，确保 DB 执行顺序为 DELETE → INSERT
            stale = Reservation.query.filter_by(
                team_id=g.team.id, start_time=start_time, status="cancelled"
            ).first()
            if stale:
                db.session.delete(stale)
                db.session.flush()

            reservation = Reservation(
                team_id=g.team.id,
                task_id=task.id,
                start_time=start_time,
                notes=request.form.get("notes", "").strip(),
                created_by=g.team.name,
            )
            db.session.add(reservation)

            # flush 后二次校验，防止并发击穿
            db.session.flush()
            task_booked_after = Reservation.query.filter_by(
                task_id=task.id,
                start_time=start_time,
                status="confirmed",
            ).count()
            if task_booked_after > 1:
                db.session.rollback()
                flash("预约失败：该时段任务已被抢占，请刷新后重试", "warning")
                return redirect(url_for("main.index"))

            db.session.commit()

        finally:
            try:
                lock.release()
            except _redis_lib.RedisError:
                pass

        flash(
            f"预约成功！任务：{task.name}，时间：{start_time.strftime('%Y-%m-%d %H:00')}",
            "success",
        )
        return redirect(url_for("main.index"))

    return render_template(
        "reservation/form.html", task=task, machine=machine, team=g.team
    )


@bp.route("/delete/<int:res_id>", methods=["POST"])
@team_required
def delete(res_id):
    """取消预约，释放配额"""
    if not in_booking_window():
        flash("当前不在预约窗口，无法取消预约", "warning")
        return redirect(url_for("main.index"))

    reservation = Reservation.query.get_or_404(res_id)
    if reservation.team_id != g.team.id:
        flash("无权删除他人的预约", "danger")
        return redirect(url_for("main.index"))

    task_name = reservation.task.name
    reservation.status = "cancelled"
    db.session.commit()
    flash(f"已取消预约：{task_name}", "success")
    return redirect(url_for("main.index"))
