"""环境变量和路径配置。"""
from __future__ import annotations

import os
from datetime import timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

ROOT = Path(__file__).resolve().parents[1]
try:
    SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")
except ZoneInfoNotFoundError:
    # Windows 未安装 tzdata 时的兜底；上海无夏令时，固定 UTC+8 等价。
    SHANGHAI_TZ = timezone(timedelta(hours=8))


def load_env(env_file: str | Path | None = None) -> None:
    """加载 .env，但不覆盖已存在的进程环境变量（CNB secrets 优先）。"""
    path = Path(env_file) if env_file else ROOT / ".env"
    if not path.exists():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("'\"")
        if key:
            os.environ.setdefault(key, value)


def get_env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value


def require_env(name: str) -> str:
    value = get_env(name)
    if not value:
        raise RuntimeError(f"缺少环境变量：{name}")
    return value