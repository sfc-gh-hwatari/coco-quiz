"""Shared helpers for the coco-quiz pipeline (stdlib only)."""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "docs" / "data"
CONFIG_DIR = REPO_ROOT / "config"
JST = timezone(timedelta(hours=9))


def load_json(path: Path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    with path.open(encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, obj, *, pretty: bool = True) -> None:
    """Write JSON atomically so a failed run never leaves a half-written file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=2 if pretty else None)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def load_config() -> dict:
    return load_json(CONFIG_DIR / "quiz_config.json")


def load_feeds() -> dict:
    return load_json(CONFIG_DIR / "feeds.json")


def now_jst() -> datetime:
    return datetime.now(JST)


def iso(dt: datetime) -> str:
    return dt.astimezone(JST).isoformat(timespec="seconds")


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=JST)


def empty_index() -> dict:
    return {"version": 1, "updated_at": None, "history_watermark": None, "days": []}


def load_index(data_dir: Path = DATA_DIR) -> dict:
    index = load_json(Path(data_dir) / "index.json") or empty_index()
    index.setdefault("days", [])
    index.setdefault("history_watermark", None)
    return index


def history_window(index: dict, config: dict, now: datetime) -> tuple[datetime, datetime]:
    """Sessions to read: since the last published watermark, bounded to max_lookback_days."""
    hist = config["history"]
    floor = now - timedelta(days=hist["max_lookback_days"])
    watermark = parse_iso(index.get("history_watermark"))
    since = watermark if watermark else now - timedelta(days=hist["initial_lookback_days"])
    return max(since, floor), now


def updates_since(index: dict, config: dict, now: datetime) -> datetime:
    """Release notes to read: at least min_lookback_days, at most max_lookback_days."""
    upd = config["updates"]
    since, _ = history_window(index, config, now)
    since = min(since, now - timedelta(days=upd["min_lookback_days"]))
    return max(since, now - timedelta(days=upd["max_lookback_days"]))
