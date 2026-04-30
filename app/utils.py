from functools import wraps
from flask import session, redirect, url_for, g
from app.models import Team


def team_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "team_id" not in session:
            return redirect(url_for("auth.login"))
        g.team = Team.query.get(session["team_id"])
        if not g.team or not g.team.is_active:
            session.pop("team_id", None)
            return redirect(url_for("auth.login"))
        return f(*args, **kwargs)
    return decorated
