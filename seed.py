#!/usr/bin/env python3
"""RC ICRA 评测预约系统初始化脚本

用法:
  uv run python seed.py                                  # 仅初始化机器和任务
  uv run python seed.py --with-teams                    # 创建示例队伍
  uv run python seed.py --import-teams teams.json       # 从 JSON 文件导入队伍
  uv run python seed.py --create-admin admin admin123   # 创建管理员账户
"""
import argparse
import json
import sys
from app import create_app
from app.extensions import db
from app.models import AdminUser, Team, Machine, Task, Reservation

MACHINES = [
    {"name": "G2-1", "model": "G2", "description": "操作机器人 G2 #1"},
    {"name": "G2-2", "model": "G2", "description": "操作机器人 G2 #2"},
]

TASKS = [
    {"name": "简单任务：取一个物品", "difficulty": "simple", "machine_name": "G2-1", "order_num": 1},
    {"name": "中等任务：取两个物品", "difficulty": "medium", "machine_name": "G2-2", "order_num": 2},
]

SAMPLE_TEAMS = ["Alpha队", "Beta队", "Gamma队", "Delta队", "Epsilon队"]


def reset_data(app):
    """清除旧数据"""
    with app.app_context():
        from app.models import Reservation
        Reservation.query.delete()
        Task.query.delete()
        Machine.query.delete()
        db.session.commit()
        print("🗑️  已清除全部预约、任务、机器数据")


def seed_machines(app):
    """初始化机器"""
    with app.app_context():
        added = updated = 0
        for data in MACHINES:
            existing = Machine.query.filter_by(name=data["name"]).first()
            if existing:
                existing.model = data["model"]
                existing.description = data["description"]
                updated += 1
            else:
                db.session.add(Machine(**data))
                added += 1
        db.session.commit()
        print(f"✅ 机器初始化完成（新增 {added} 台，更新 {updated} 台，共 {Machine.query.count()} 台）")


def seed_tasks(app):
    """初始化任务"""
    with app.app_context():
        machine_map = {m.name: m.id for m in Machine.query.all()}
        added = updated = 0
        for data in TASKS:
            existing = Task.query.filter_by(name=data["name"]).first()
            if existing:
                existing.difficulty = data["difficulty"]
                existing.machine_id = machine_map[data["machine_name"]]
                existing.order_num = data["order_num"]
                updated += 1
            else:
                task = Task(
                    name=data["name"],
                    difficulty=data["difficulty"],
                    machine_id=machine_map[data["machine_name"]],
                    order_num=data["order_num"],
                )
                db.session.add(task)
                added += 1
        db.session.commit()
        print(f"✅ 任务初始化完成（新增 {added} 个，更新 {updated} 个，共 {Task.query.count()} 个）")


def import_teams_from_json(app, filepath):
    """从 JSON 文件导入队伍"""
    try:
        with open(filepath, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        print(f"❌ 文件不存在：{filepath}", file=sys.stderr)
        sys.exit(1)
    except json.JSONDecodeError as e:
        print(f"❌ JSON 解析失败：{e}", file=sys.stderr)
        sys.exit(1)

    if not isinstance(data, list):
        print("❌ JSON 根节点须为数组（list）", file=sys.stderr)
        sys.exit(1)

    with app.app_context():
        added = updated = skipped = 0
        for i, item in enumerate(data):
            if not isinstance(item, dict):
                print(f"   ⚠️  第 {i+1} 项不是对象，已跳过")
                skipped += 1
                continue

            name = str(item.get("username") or "").strip()
            token = str(item.get("user_id") or "").strip()

            if not name or not token:
                print(f"   ⚠️  第 {i+1} 项缺少 username 或 user_id，已跳过：{item}")
                skipped += 1
                continue

            token_owner = Team.query.filter_by(token=token).first()
            existing = Team.query.filter_by(name=name).first()

            if token_owner and (existing is None or token_owner.id != existing.id):
                print(f"   ⚠️  token 冲突，已跳过：{name}（token 已被「{token_owner.name}」使用）")
                skipped += 1
                continue

            if existing:
                if existing.token != token:
                    existing.token = token
                    print(f"   🔄 更新 token：{name}")
                    updated += 1
                else:
                    skipped += 1
            else:
                db.session.add(Team(name=name, token=token))
                print(f"   ➕ 新增：{name}")
                added += 1

        db.session.commit()
        print(f"✅ 队伍导入完成（新增 {added}，更新 {updated}，跳过 {skipped}，共 {Team.query.count()} 支）")


def seed_sample_teams(app):
    """创建示例队伍"""
    with app.app_context():
        added = 0
        for name in SAMPLE_TEAMS:
            if not Team.query.filter_by(name=name).first():
                token = Team.generate_token()
                db.session.add(Team(name=name, token=token))
                print(f"   {name:<12} → {token}")
                added += 1
        db.session.commit()
        print(f"✅ 示例队伍创建完成（新增 {added} 支）")


def create_admin(app, username, password):
    """创建管理员账户"""
    with app.app_context():
        if AdminUser.query.filter_by(username=username).first():
            print(f"⚠️  管理员「{username}」已存在，跳过")
            return
        admin = AdminUser(username=username)
        admin.set_password(password)
        db.session.add(admin)
        db.session.commit()
        print(f"✅ 管理员「{username}」创建成功")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="RC ICRA 评测预约系统初始化脚本")
    parser.add_argument("--reset", action="store_true", help="清除旧机器和任务后重新初始化")
    parser.add_argument("--with-teams", action="store_true", help="创建示例队伍")
    parser.add_argument(
        "--import-teams",
        metavar="FILE",
        help="从 JSON 文件导入队伍（格式：[{username, user_id}, ...]）",
    )
    parser.add_argument(
        "--create-admin",
        nargs=2,
        metavar=("USERNAME", "PASSWORD"),
        help="创建管理员账户",
    )
    args = parser.parse_args()

    app = create_app()
    with app.app_context():
        db.create_all()

    if args.reset:
        reset_data(app)
        seed_machines(app)
        seed_tasks(app)
    else:
        seed_machines(app)
        seed_tasks(app)

    if args.with_teams:
        seed_sample_teams(app)

    if args.import_teams:
        import_teams_from_json(app, args.import_teams)

    if args.create_admin:
        create_admin(app, args.create_admin[0], args.create_admin[1])

    print("\n🎉 初始化完成！")
    if not args.create_admin:
        print("   提示：运行以下命令创建管理员账户：")
        print("   uv run python seed.py --create-admin admin yourpassword")
        print("   提示：运行以下命令导入队伍信息：")
        print("   uv run python seed.py --import-teams teams.json")
