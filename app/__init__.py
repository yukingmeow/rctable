import os
from datetime import timedelta
from flask import Flask
from config import config
from app.extensions import db, migrate, login_manager, redis_client


def create_app(config_name=None):
    if config_name is None:
        config_name = os.getenv("FLASK_ENV", "default")

    app = Flask(__name__)
    app.config.from_object(config[config_name])

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    redis_client.init_app(app)

    @app.template_filter("to_beijing")
    def to_beijing(dt):
        """Convert a naive UTC datetime to Beijing time (UTC+8) string."""
        if dt is None:
            return "—"
        return (dt + timedelta(hours=8)).strftime("%m-%d %H:%M")

    from app.routes.auth import bp as auth_bp
    from app.routes.admin import bp as admin_bp
    from app.routes.reservation import bp as reservation_bp
    from app.routes.main import bp as main_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(reservation_bp)
    app.register_blueprint(main_bp)

    os.makedirs(app.instance_path, exist_ok=True)

    return app
