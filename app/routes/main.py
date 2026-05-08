from datetime import datetime, timedelta, date, timezone
from flask import Blueprint, render_template, g
from app.models import Reservation, Task, Machine
from app.utils import team_required
from app.routes.reservation import (
    in_booking_window, BOOKING_WINDOW_START, BOOKING_WINDOW_END,
    get_week_friday, is_workday, SPECIAL_WORKDAYS, DEADLINE,
    BEIJING_TZ, BYPASS_BOOKING_WINDOW,
)

bp = Blueprint("main", __name__)

TIME_SLOTS = [10, 13, 15, 17]


def get_week_days():
    """返回本周工作日列表（含调休周六）；若今天是非工作周末则取下周。"""
    today = date.today()
    monday = today - timedelta(days=today.weekday())
    if today.weekday() >= 5 and today not in SPECIAL_WORKDAYS:
        monday += timedelta(weeks=1)
    days = [monday + timedelta(days=i) for i in range(5)]
    saturday = monday + timedelta(days=5)
    if saturday in SPECIAL_WORKDAYS:
        days.append(saturday)
    return days


@bp.route("/")
@team_required
def index():
    today = datetime.now(BEIJING_TZ).date()
    bookable_date = today + timedelta(days=1)
    can_book = in_booking_window()

    # 仅 T+1 且为工作日时可预约；bypass 模式下找到下一个工作日
    if BYPASS_BOOKING_WINDOW:
        candidate = bookable_date
        while not is_workday(candidate) and candidate <= DEADLINE:
            candidate = candidate + timedelta(days=1)
        bookable_date = candidate
        bookable_dates = {bookable_date}
    else:
        bookable_dates = {bookable_date} if is_workday(bookable_date) else set()

    week_days = get_week_days()
    start_dt = datetime.combine(week_days[0], datetime.min.time())
    end_dt = datetime.combine(week_days[-1], datetime.max.time())

    week_reservations = (
        Reservation.query.filter_by(team_id=g.team.id, status="confirmed")
        .filter(Reservation.start_time >= start_dt, Reservation.start_time <= end_dt)
        .all()
    )

    from collections import defaultdict
    res_map = defaultdict(list)
    for r in week_reservations:
        res_map[(r.start_time.date(), r.start_time.hour)].append(r)

    # 统计已用配额
    total_reservations = Reservation.query.filter_by(
        team_id=g.team.id, status="confirmed"
    ).count()

    all_tasks = sorted(Task.query.all(), key=lambda t: t.order_num)
    machines = Machine.query.all()

    # 每时段已预约的 task_id 集合（仅本队，用于显示本队预约）
    slot_booked = {
        f"{d.strftime('%Y-%m-%d')}_{hour}": [r.task_id for r in res_list]
        for (d, hour), res_list in res_map.items()
    }

    # 该队伍已预约的所有 task_id（同一时段只能一个）
    team_booked_slots = {
        f"{d.strftime('%Y-%m-%d')}_{hour}": True
        for (d, hour) in res_map.keys()
    }

    # 全局：所有队伍本周已预约的 task_id（用于判断任务是否还可预约）
    all_week_res = (
        Reservation.query.filter_by(status="confirmed")
        .filter(Reservation.start_time >= start_dt, Reservation.start_time <= end_dt)
        .all()
    )
    all_res_map = defaultdict(list)
    for r in all_week_res:
        all_res_map[(r.start_time.date(), r.start_time.hour)].append(r)
    all_slot_booked = {
        f"{d.strftime('%Y-%m-%d')}_{hour}": [r.task_id for r in res_list]
        for (d, hour), res_list in all_res_map.items()
    }

    return render_template(
        "index.html",
        team=g.team,
        total_reservations=total_reservations,
        max_quota=6,
        task_count=len(all_tasks),
        week_days=week_days,
        time_slots=TIME_SLOTS,
        res_map=res_map,
        all_tasks=all_tasks,
        machines=machines,
        slot_booked=slot_booked,
        all_slot_booked=all_slot_booked,
        team_booked_slots=team_booked_slots,
        can_book=can_book,
        bookable_dates=bookable_dates,
        booking_window_start=BOOKING_WINDOW_START,
        booking_window_end=BOOKING_WINDOW_END,
    )


@bp.route("/tasks")
@team_required
def tasks():
    machines = Machine.query.all()
    tasks = sorted(Task.query.all(), key=lambda t: t.order_num)
    
    booked_task_ids = {
        r.task_id
        for r in Reservation.query.filter_by(team_id=g.team.id, status="confirmed").all()
    }
    
    return render_template(
        "tasks.html",
        machines=machines,
        tasks=tasks,
        booked_task_ids=booked_task_ids,
        team=g.team,
    )
