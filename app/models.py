import secrets
from datetime import datetime
from flask_login import UserMixin
from sqlalchemy import Index, text
from werkzeug.security import generate_password_hash, check_password_hash
from app.extensions import db, login_manager


class AdminUser(UserMixin, db.Model):
    __tablename__ = "admin_users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def __repr__(self):
        return f"<AdminUser {self.username}>"


class Team(db.Model):
    __tablename__ = "teams"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(128), unique=True, nullable=False)
    token = db.Column(db.String(64), unique=True, nullable=False)
    is_active = db.Column(db.Boolean, default=True)
    total_quota = db.Column(db.Integer, default=6)  # 每支队伍总配额 6
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    reservations = db.relationship("Reservation", backref="team", lazy="dynamic")

    @staticmethod
    def generate_token():
        return secrets.token_urlsafe(32)

    def get_used_quota(self):
        """获取已使用的配额"""
        return Reservation.query.filter_by(
            team_id=self.id, status="confirmed"
        ).count()

    def get_remaining_quota(self):
        """获取剩余配额"""
        return max(0, self.total_quota - self.get_used_quota())

    def __repr__(self):
        return f"<Team {self.name}>"



class Task(db.Model):
    __tablename__ = "tasks"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(128), nullable=False)
    difficulty = db.Column(db.String(20), nullable=False)  # 'simple' or 'medium'
    machine_id = db.Column(db.Integer, db.ForeignKey("machines.id"), nullable=False)
    description = db.Column(db.Text)
    order_num = db.Column(db.Integer, default=0)

    machine = db.relationship("Machine", backref="tasks")
    reservations = db.relationship("Reservation", backref="task", lazy="dynamic")

    def __repr__(self):
        return f"<Task {self.name} ({self.difficulty})>"


class Machine(db.Model):
    __tablename__ = "machines"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(64), unique=True, nullable=False)
    model = db.Column(db.String(20), default="G2", nullable=False)
    count = db.Column(db.Integer, default=1, nullable=False)  # 该型号可用机器总数
    description = db.Column(db.Text)

    def available_count_at(self, start_time):
        booked = (
            Reservation.query.join(Task)
            .filter(
                Task.machine_id == self.id,
                Reservation.start_time == start_time,
                Reservation.status == "confirmed",
            )
            .count()
        )
        return max(0, self.count - booked)

    def __repr__(self):
        return f"<Machine {self.name} ({self.model})>"


class Reservation(db.Model):
    __tablename__ = "reservations"

    id = db.Column(db.Integer, primary_key=True)
    team_id = db.Column(db.Integer, db.ForeignKey("teams.id"), nullable=False)
    task_id = db.Column(db.Integer, db.ForeignKey("tasks.id"), nullable=False)
    start_time = db.Column(db.DateTime, nullable=False)
    status = db.Column(db.String(20), default="confirmed", nullable=False)
    notes = db.Column(db.Text)
    created_by = db.Column(db.String(128))  # 创建人（队伍名或管理员用户名）
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    __table_args__ = (
        # 仅对 confirmed 记录生效的偏函数索引，允许 cancelled 历史记录共存
        Index(
            "uq_team_task_slot",
            "team_id", "task_id", "start_time",
            unique=True,
            sqlite_where=text("status = 'confirmed'"),
        ),
        Index(
            "uq_team_slot",
            "team_id", "start_time",
            unique=True,
            sqlite_where=text("status = 'confirmed'"),
        ),
    )

    def __repr__(self):
        return f"<Reservation team={self.team_id} task={self.task_id} [{self.status}]>"


@login_manager.user_loader
def load_user(user_id):
    return AdminUser.query.get(int(user_id))
