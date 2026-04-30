# RC ICRA 评测预约系统

基于 Flask 的 ICRA 机器人比赛真机评测预约管理平台，支持参赛队伍在线预约评测时段，管理员统一排班与导出。两台 G2 机器人各绑定一个任务，每支队伍共享 6 个预约配额，同一时段只能预约一个任务。

---

## 目录

- [环境要求](#环境要求)
- [本地开发](#本地开发)
- [生产部署（Linux 服务器）](#生产部署linux-服务器)
  - [方式一：systemd（有 systemd 的系统）](#方式一systemd有-systemd-的系统)
  - [方式二：Supervisor（Docker 容器 / 无 systemd）](#方式二supervisor-docker-容器--无-systemd)
  - [方式三：nohup 快速启动](#方式三nohup-快速启动)
- [Nginx 反向代理](#nginx-反向代理)
- [环境变量说明](#环境变量说明)
- [初始化数据](#初始化数据)
- [预约规则](#预约规则)
- [管理后台](#管理后台)
- [常用命令](#常用命令)

---

## 环境要求

| 工具 | 版本要求 |
|------|----------|
| Python | ≥ 3.10 |
| [uv](https://github.com/astral-sh/uv) | 最新版 |
| Redis | 任意版本（防并发超约） |
| SQLite | 系统自带（或配置 PostgreSQL/MySQL） |

---

## 本地开发

```bash
# 1. 克隆仓库
git clone <repo-url>
cd RC_reserve_icra

# 2. 安装依赖（uv 自动创建虚拟环境）
uv sync

# 3. 配置环境变量
cp .env.example .env
# 编辑 .env，至少设置 SECRET_KEY

# 4. 初始化数据库与基础数据
uv run python seed.py

# 5. 创建管理员账户
uv run python seed.py --create-admin admin yourpassword

# 6. 导入队伍信息
uv run python seed.py --import-teams teams.json

# 7. 启动开发服务器（http://localhost:5000）
uv run python run.py
```

---

## 生产部署（Linux 服务器）

先完成依赖安装与配置：

### 1. 安装依赖

```bash
# 安装 uv（如未安装）
curl -Lf https://astral.sh/uv/install.sh | sh

uv sync --no-dev
```

### 2. 配置环境变量

```bash
cp .env.example .env
```

编辑 `.env`：

```ini
FLASK_ENV=production
SECRET_KEY=<随机生成的长字符串>
REDIS_URL=redis://localhost:6379/0
# 使用默认 SQLite（适合小规模），或改为 PostgreSQL：
# DATABASE_URL=postgresql://user:password@localhost/rc_reserve_icra
```

生成随机 `SECRET_KEY`：

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

### 3. 初始化数据库与种子数据

```bash
uv run python seed.py
uv run python seed.py --create-admin admin yourpassword
uv run python seed.py --import-teams teams.json
```

---

### 方式一：systemd（有 systemd 的系统）

适用于标准 Ubuntu / Debian / CentOS 物理机或虚拟机。

创建 `/etc/systemd/system/rc_reserve_icra.service`：

```ini
[Unit]
Description=RC ICRA Reserve Flask App
After=network.target redis.service

[Service]
User=www-data
WorkingDirectory=/path/to/RC_reserve_icra
Environment="PATH=/path/to/RC_reserve_icra/.venv/bin"
EnvironmentFile=/path/to/RC_reserve_icra/.env
ExecStart=/path/to/RC_reserve_icra/.venv/bin/gunicorn \
    --workers 2 \
    --bind 127.0.0.1:8000 \
    --access-logfile /var/log/rc_reserve_icra/access.log \
    --error-logfile /var/log/rc_reserve_icra/error.log \
    "run:app"
Restart=always

[Install]
WantedBy=multi-user.target
```

```bash
sudo mkdir -p /var/log/rc_reserve_icra
sudo chown www-data:www-data /var/log/rc_reserve_icra

sudo systemctl daemon-reload
sudo systemctl enable rc_reserve_icra
sudo systemctl start rc_reserve_icra
sudo systemctl status rc_reserve_icra
```

---

### 方式二：Supervisor（Docker 容器 / 无 systemd）

适用于 Docker 容器或其他不带 systemd 的环境（`systemctl: command not found`）。

```bash
# 用 uv 全局安装 supervisor
uv tool install supervisor
```

创建配置文件：

```bash
mkdir -p /etc/supervisor/conf.d

cat > /etc/supervisor/supervisord.conf << 'EOF'
[unix_http_server]
file=/tmp/supervisor.sock

[supervisord]
logfile=/var/log/supervisord.log
pidfile=/tmp/supervisord.pid
nodaemon=false

[rpcinterface:supervisor]
supervisor.rpcinterface_factory = supervisor.rpcinterface:make_main_rpcinterface

[supervisorctl]
serverurl=unix:///tmp/supervisor.sock

[include]
files = /etc/supervisor/conf.d/*.conf
EOF
```

创建应用配置 `/etc/supervisor/conf.d/rc_reserve_icra.conf`：

```ini
[program:rc_reserve_icra]
directory=/path/to/RC_reserve_icra
command=/path/to/RC_reserve_icra/.venv/bin/gunicorn --workers 2 --bind 0.0.0.0:5000 --access-logfile - --error-logfile - "run:app"
autostart=true
autorestart=true
stderr_logfile=/var/log/rc_reserve_icra.err.log
stdout_logfile=/var/log/rc_reserve_icra.out.log
environment=FLASK_ENV="production"
```

启动：

```bash
supervisord -c /etc/supervisor/supervisord.conf
supervisorctl -c /etc/supervisor/supervisord.conf status
```

常用 Supervisor 命令：

```bash
supervisorctl -c /etc/supervisor/supervisord.conf status                   # 查看状态
supervisorctl -c /etc/supervisor/supervisord.conf restart rc_reserve_icra  # 重启服务
supervisorctl -c /etc/supervisor/supervisord.conf tail rc_reserve_icra     # 查看日志
```

---

### 方式三：nohup 快速启动

适合临时测试，进程不会自动重启：

```bash
cd ~/RC_reserve_icra
nohup .venv/bin/gunicorn --workers 2 --bind 0.0.0.0:5000 "run:app" > gunicorn.log 2>&1 &

# 验证启动
cat gunicorn.log
curl http://localhost:5000
```

停止：

```bash
kill $(pgrep -f "gunicorn.*run:app")
```

---

## Nginx 反向代理

```nginx
server {
    listen 80;
    server_name your-domain.com;

    location /static/ {
        alias /path/to/RC_reserve_icra/app/static/;
        expires 30d;
    }

    location / {
        proxy_pass http://127.0.0.1:5000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

```bash
sudo nginx -t && sudo nginx -s reload
```

HTTPS 推荐使用 [Certbot](https://certbot.eff.org/)：

```bash
sudo certbot --nginx -d your-domain.com
```

---

## 环境变量说明

| 变量 | 必填 | 默认值 | 说明 |
|------|------|--------|------|
| `SECRET_KEY` | ✅ | `dev-secret-key-change-in-production` | Flask 会话加密密钥，生产环境必须修改 |
| `FLASK_ENV` | — | `development` | `development` 或 `production` |
| `DATABASE_URL` | — | `sqlite:///instance/rc_reserve.db` | 数据库连接串，支持 SQLite / PostgreSQL / MySQL |
| `REDIS_URL` | — | `redis://localhost:6379/0` | Redis 连接串，用于预约并发锁 |
| `BYPASS_BOOKING_WINDOW` | — | `0` | 设为 `1` 跳过预约时间窗口限制（仅用于测试） |

---

## 初始化数据

`seed.py` 脚本支持以下操作（均为幂等，可重复运行）：

```bash
# 初始化机器与任务数据
uv run python seed.py

# 重置机器/任务后重新初始化（不影响队伍和预约记录）
uv run python seed.py --reset

# 创建管理员账户
uv run python seed.py --create-admin admin yourpassword

# 从 JSON 文件导入队伍（推荐）
uv run python seed.py --import-teams teams.json

# 创建测试示例队伍
uv run python seed.py --with-teams

# 一次性完成所有初始化
uv run python seed.py --reset --import-teams teams.json --create-admin admin yourpassword
```

**teams.json 格式：**

```json
[
  {"username": "Alpha队", "user_id": "abc123"},
  {"username": "Beta队",  "user_id": "def456"}
]
```

其中 `user_id` 即为队伍登录使用的 token。

---

## 预约规则

| 规则 | 说明 |
|------|------|
| 任务绑定机器 | 简单任务（取1件）→ G2-1；中等任务（取2件）→ G2-2，不可切换 |
| 每队配额 | 共 **6 次**，用完不可再约 |
| 同时段限制 | 同一队伍同一时段只能预约 **1 个任务** |
| 可预约时段 | 10:00 / 13:00 / 15:00 / 17:00 |
| 预约窗口 | 每天 10:00–17:00（北京时间），仅在次日为工作日时开放 |
| 日期范围 | 5/24 为最后预约日，5/25 为最后评测日，之后系统关闭预约 |

---

## 管理后台

访问 `/admin` 使用管理员账户登录，可：

- 查看本周全部预约排班
- 手动创建或删除预约
- 按日期导出预约表（Excel）
- 管理队伍、机器、任务

---

## 常用命令

```bash
# systemd 环境
sudo systemctl status rc_reserve_icra
sudo systemctl restart rc_reserve_icra
sudo journalctl -u rc_reserve_icra -f

# Supervisor 环境
supervisorctl -c /etc/supervisor/supervisord.conf status
supervisorctl -c /etc/supervisor/supervisord.conf restart rc_reserve_icra
supervisorctl -c /etc/supervisor/supervisord.conf tail rc_reserve_icra
```
