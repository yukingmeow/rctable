from flask_sqlalchemy import SQLAlchemy
from flask_migrate import Migrate
from flask_login import LoginManager
import redis as _redis

db = SQLAlchemy()
migrate = Migrate()
login_manager = LoginManager()
login_manager.login_view = "admin.login"
login_manager.login_message = "请先登录管理后台"


class _RedisClient:
    """薄封装，支持 app factory 模式；提供分布式锁接口。"""

    def __init__(self):
        self._client: _redis.Redis | None = None

    def init_app(self, app):
        url = app.config.get("REDIS_URL", "redis://localhost:6379/0")
        self._client = _redis.Redis.from_url(url, decode_responses=True)

    def lock(self, name: str, timeout: float = 10, blocking_timeout: float = 8):
        """返回一个 redis.lock.Lock，可用作上下文管理器。"""
        if self._client is None:
            raise RuntimeError("Redis client not initialized — call init_app first")
        return self._client.lock(name, timeout=timeout, blocking_timeout=blocking_timeout)


redis_client = _RedisClient()
