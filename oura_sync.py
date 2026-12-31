#!/usr/bin/env python3
"""Oura V2 → private local SQLite. See LOCAL.md for this installation."""
from __future__ import annotations

import argparse
import datetime as dt
import fcntl
import json
import math
import os
import sqlite3
import urllib.parse
from contextlib import closing, contextmanager
from pathlib import Path
from zoneinfo import ZoneInfo

from oura_auth import Keychain, Problem, Session, authorize

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "data" / "oura.db"
BEIJING = ZoneInfo("Asia/Shanghai")
API_BASE = "https://api.ouraring.com/v2/usercollection/"
# Explicit projections avoid retaining per-interval signals, ring IDs and unnecessary fields.
COLUMNS = {
    "daily_sleep": ("score",),
    "daily_readiness": ("score", "temperature_deviation"),
    "daily_activity": ("score", "steps", "active_calories", "high_activity_time",
                       "medium_activity_time", "sedentary_time"),
    "sleep": ("type", "bedtime_start", "bedtime_end", "total_sleep_duration",
              "deep_sleep_duration", "light_sleep_duration", "rem_sleep_duration", "awake_time",
              "time_in_bed", "latency", "efficiency", "average_hrv", "lowest_heart_rate",
              "average_breath"),
}
BACKFILL = 193  # last complete week's 180-day window plus up to 13 days
REVISION = 7
CHUNK = 30


def now():
    return dt.datetime.now(BEIJING)


def private_dir(path):
    if path.is_symlink():
        raise Problem("本地目录异常，已停止写入。")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.chmod(0o700)


@contextmanager
def exclusive():
    private_dir(DB_PATH.parent)
    fd = os.open(DB_PATH.parent / ".sync.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Problem("已有同步或授权正在运行，本次跳过。", 5) from None
        yield
    finally:
        os.close(fd)


SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    endpoint   TEXT NOT NULL,
    id         TEXT NOT NULL,
    day        TEXT,
    json       TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (endpoint, id)
);
CREATE INDEX IF NOT EXISTS idx_records_ep_day ON records(endpoint, day);
CREATE TABLE IF NOT EXISTS heartrate (
    ts     TEXT PRIMARY KEY,
    bpm    INTEGER,
    source TEXT
);
CREATE TABLE IF NOT EXISTS sync_state (
    endpoint  TEXT PRIMARY KEY,
    last_day  TEXT,
    synced_at TEXT
);
CREATE TABLE IF NOT EXISTS personal_info (
    id TEXT PRIMARY KEY, json TEXT, fetched_at TEXT
);
"""


# A complete new API snapshot supersedes older rows for each requested day.
# No deletion of historical records when the API temporarily returns an empty page.
SCHEMA += """
CREATE TABLE IF NOT EXISTS coverage (
    endpoint TEXT, day TEXT, fetched_at TEXT NOT NULL, PRIMARY KEY(endpoint, day)
);
CREATE VIEW IF NOT EXISTS current_records AS
 SELECT r.* FROM records AS r LEFT JOIN coverage AS c USING(endpoint,day)
 WHERE c.fetched_at IS NULL OR r.fetched_at = c.fetched_at;
CREATE TABLE IF NOT EXISTS origin (kind TEXT NOT NULL);
"""


def db(path=None, *, demo=False):
    path = Path(path) if path else DB_PATH
    if path.is_symlink() or (demo and path.resolve() == DB_PATH.resolve()):
        raise Problem("数据库路径不安全，已停止写入。")
    private_dir(path.parent)
    con = sqlite3.connect(path)
    try:
        path.chmod(0o600)
        kind = "demo" if demo else "oura"
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if tables and ("origin" not in tables or con.execute("SELECT kind FROM origin").fetchall() != [(kind,)]):
            raise Problem("数据库来源不符，未混用演示数据或未知数据。")
        con.executescript(SCHEMA)
        if not tables:
            with con:
                con.execute("INSERT INTO origin VALUES (?)", (kind,))
        return con
    except Exception:
        con.close()
        raise


def read_record(ep, obj):
    if not isinstance(obj, dict) or not isinstance(obj.get("id"), str) or not obj["id"]:
        raise Problem("Oura 记录缺少标识，未更新本地数据。")
    try:
        day = dt.date.fromisoformat(obj["day"])
        if day.isoformat() != obj["day"]:
            raise ValueError
    except (ValueError, TypeError, KeyError):
        raise Problem("Oura 日期异常，未更新本地数据。") from None
    result = {"id": obj["id"], "day": obj["day"]}
    for key in COLUMNS[ep]:
        v = obj.get(key)
        if v is not None:
            if key in ("type", "bedtime_start", "bedtime_end"):
                if not isinstance(v, str):
                    raise Problem("Oura 睡眠字段异常。")
            elif (type(v) not in (int, float) or not math.isfinite(v) or
                  (key != "temperature_deviation" and v < 0) or
                  (key in ("score", "efficiency") and v > 100)):
                raise Problem("Oura 指标格式异常，未更新本地数据。")
        result[key] = v
    return day, result


def fetch(session, ep, start, end):
    # The API can filter by UTC instants even for date ranges. In Asia/Shanghai
    # an activity day or bedtime can begin on the previous UTC date. Pad both
    # edges, then keep only records whose Oura day is in the intended window.
    params = {"start_date": (start - dt.timedelta(days=1)).isoformat(),
              "end_date": (end + dt.timedelta(days=1)).isoformat(),
              "fields": ",".join(("id", "day") + COLUMNS[ep])}
    seen = set()
    for _ in range(100):
        page = session.get(API_BASE + ep + "?" + urllib.parse.urlencode(params))
        if not isinstance(page.get("data"), list):
            raise Problem("Oura 响应不完整，未更新本地数据。")
        for obj in page["data"]:
            day, rec = read_record(ep, obj)
            if start <= day <= end:
                yield rec
        nxt = page.get("next_token")
        if nxt is None or nxt == "":
            return
        if not isinstance(nxt, str) or nxt in seen:
            break
        params["next_token"] = nxt
        seen.add(nxt)
    raise Problem("Oura 分页异常，未更新本地数据。")


def sync(con, session, today, start=None):
    """Commit only once all four collections and every page have been validated."""
    stamp = now().isoformat(timespec="microseconds")
    with con:
        for ep in COLUMNS:
            prior = con.execute("SELECT last_day FROM sync_state WHERE endpoint=?", (ep,)).fetchone()
            first = start or (min(today, dt.date.fromisoformat(prior[0])) - dt.timedelta(days=REVISION)
                              if prior else today - dt.timedelta(days=BACKFILL))
            if first > today:
                raise Problem("回填起点不能晚于北京时间今天。")
            days = {}
            while first <= today:
                last = min(today, first + dt.timedelta(days=CHUNK-1))
                for rec in fetch(session, ep, first, last):
                    day, rid = rec["day"], rec["id"]
                    if ep != "sleep" and day in days:
                        if days[day] != rid:
                            raise Problem("同一日期出现冲突记录，未更新本地数据。")
                    if ep != "sleep":
                        days[day] = rid
                    con.execute("INSERT OR REPLACE INTO records VALUES (?,?,?,?,?)",
                                (ep, rid, day, json.dumps(rec, allow_nan=False), stamp))
                con.executemany("INSERT OR REPLACE INTO coverage VALUES (?,?,?)",
                                ((ep, (first + dt.timedelta(days=i)).isoformat(), stamp)
                                 for i in range((last-first).days+1)))
                first = last + dt.timedelta(days=1)
            con.execute("INSERT OR REPLACE INTO sync_state VALUES (?,?,?)", (ep, today.isoformat(), stamp))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("auth").add_argument("--replace-client", action="store_true")
    sub.add_parser("status")
    sub.add_parser("sync").add_argument("--start", type=dt.date.fromisoformat)
    args = parser.parse_args()
    try:
        with exclusive():
            if args.cmd == "auth":
                authorize(Keychain(interactive=True), args.replace_client)
                print("Oura 已授权，凭据已存入本机钥匙串。")
            elif args.cmd == "sync":
                session = Session(Keychain())
                with closing(db()) as con:
                    sync(con, session, now().date(), args.start)
                print("已完成 Oura 数据同步。")
            else:
                with closing(db()) as con:
                    for row in con.execute("SELECT endpoint,count(*),min(day),max(day) FROM current_records GROUP BY endpoint"):
                        print(*row)
    except Problem as exc:
        print(str(exc))
        return exc.status
    except (Exception, KeyboardInterrupt):
        print("操作未完成，请检查钥匙串、网络及本机回调端口。")
        return 4
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
