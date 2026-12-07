"""Shared settings, time helpers, state files, locking and logging for the scheduled pipeline."""
import contextlib
import hashlib
import io
import os
import sys
import time
import tomllib
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

PIPELINE_DIR = Path(__file__).resolve().parent.parent          # .../pipeline
PROJECT_DIR = PIPELINE_DIR.parent


class Config:
    def __init__(self, path=None):
        self.file = Path(path) if path else PIPELINE_DIR / "config.toml"
        raw = tomllib.loads(self.file.read_text(encoding="utf-8"))
        self.raw = raw
        p = raw["paths"]
        self.notebook = self._path(p["notebook"])
        self.source_master = self._path(p["source_master"])
        self.keyword_master = self._path(p["keyword_master"])
        self.data_dir = self._path(p["data_dir"])
        self.onedrive_dir = self._path(p["onedrive_dir"]) if p.get("onedrive_dir") else None
        s = raw["schedule"]
        self.tz = ZoneInfo(s["timezone"])
        self.daily_time = _hm(s["daily_time"])
        self.weekly_weekday = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"].index(s["weekly_day"])
        self.weekly_time = _hm(s["weekly_time"])
        self.max_age_days = int(raw["daily"]["max_publication_age_days"])
        self.duplicate_lookback_days = int(raw["daily"].get("duplicate_lookback_days", 7))
        self.weekly = raw.get("weekly", {})
        self.late_max_days = int(self.weekly.get("late_max_days", 7))

    def _path(self, value):
        path = Path(value).expanduser()
        return path if path.is_absolute() else PROJECT_DIR / path

    # ---- folders
    @property
    def state_dir(self):
        return _mk(self.data_dir / "state")

    @property
    def logs_dir(self):
        return _mk(self.data_dir / "logs")

    def daily_dir(self, day):
        return _mk(self.data_dir / "daily" / day.isoformat())

    def weekly_dir(self, week_start):
        return _mk(self.data_dir / "weekly" / week_label(week_start))


def _hm(text):
    hour, minute = text.split(":")
    return int(hour), int(minute)


def _mk(path):
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------- time
def now_utc():
    return datetime.now(timezone.utc)


def local_now(cfg):
    return now_utc().astimezone(cfg.tz)


def at_local(cfg, day, hm):
    """The given local (reporting-timezone) day and time as an aware datetime."""
    return datetime(day.year, day.month, day.day, hm[0], hm[1], tzinfo=cfg.tz)


def monday(day):
    return day - timedelta(days=day.weekday())


def week_label(week_start):
    year, number, _ = week_start.isocalendar()
    return f"{year}-W{number:02d}"


# ---------------------------------------------------------------- state tables
def read_table(path, columns=None):
    if path.exists() and path.stat().st_size > 0:
        return pd.read_csv(path, dtype=str, keep_default_na=False)
    return pd.DataFrame(columns=columns or [])


def append_table(path, rows):
    frame = pd.DataFrame(rows)
    if frame.empty:
        return
    old = read_table(path)
    pd.concat([old, frame.astype(str)], ignore_index=True).to_csv(path, index=False)


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


# ---------------------------------------------------------------- lock and log
class AlreadyRunning(RuntimeError):
    """Another job holds the lock: this call is skipped, not failed."""


@contextlib.contextmanager
def single_run(cfg, name, stale_hours=8):
    """Only one job at a time. A lock older than `stale_hours` is treated as left over from a crash."""
    lock = cfg.state_dir / "pipeline.lock"
    if lock.exists() and time.time() - lock.stat().st_mtime < stale_hours * 3600:
        raise AlreadyRunning(f"Another pipeline job is running ({lock.read_text().strip()}); {name} not started.")
    lock.write_text(f"{name} pid {os.getpid()} since {now_utc().isoformat()}")
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


class Tee(io.TextIOBase):
    def __init__(self, *streams):
        self.streams = streams

    def write(self, text):
        for stream in self.streams:
            stream.write(text)
            stream.flush()
        return len(text)

    def flush(self):
        for stream in self.streams:
            stream.flush()


@contextlib.contextmanager
def log_to(path):
    """Copy everything printed (and any error) to a log file."""
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(f"\n===== {now_utc().isoformat()} =====\n")
        out, err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = Tee(out, handle), Tee(err, handle)
        try:
            yield
        finally:
            sys.stdout, sys.stderr = out, err
