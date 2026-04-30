from flask import Blueprint, render_template, redirect, url_for, flash, request, session
from app.models import Team

bp = Blueprint("auth", __name__, url_prefix="/auth")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if "team_id" in session:
        return redirect(url_for("main.index"))
    if request.method == "POST":
        token = request.form.get("token", "").strip()
        team = Team.query.filter_by(token=token, is_active=True).first()
        if team:
            session["team_id"] = team.id
            return redirect(url_for("main.index"))
        flash("Token 无效或队伍已禁用，请检查后重试", "danger")
    return render_template("auth/login.html")


@bp.route("/logout")
def logout():
    session.pop("team_id", None)
    return redirect(url_for("auth.login"))
