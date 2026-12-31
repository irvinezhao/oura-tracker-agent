#!/usr/bin/env python3
"""Push-ready stdout only. No scheduler, send, demo or historical fallback."""
from __future__ import annotations

import argparse
import datetime as dt
import os
import sqlite3
from contextlib import closing

import oura_sync as oura
import report
from oura_auth import Keychain, Problem, Session
from presentation import change_from_baseline, mobile_html


def title(today):
    return f"Oura 日报 · {today.isoformat()}（北京时间）"


def stages(night):
    if night.get("sleep_h") is None:
        return ""
    return " · ".join(f"{label} {round(night[key]*60)} 分钟"
                      for key, label in (("deep_h", "深睡"), ("rem_h", "REM"))
                      if night.get(key) is not None)


def daily_panel(days, today):
    return mobile_html(days, today, oura.now().hour)


def summary(days, today):
    yesterday = today - dt.timedelta(days=1)
    missing = []
    insufficient = []

    def metric(key, label, unit="", *, day=today, compare=True):
        value = days.get(day.isoformat(), {}).get(key)
        if value is None:
            missing.append(key)
            return "步数待同步" if key == "steps" else f"{label}待同步"
        if key == "sleep_h":
            h, m = divmod(round(value * 60), 60)
            text = f"{label}{h}小时{m:02d}分"
        else:
            text = f"{label}{value:,.0f}{unit}"
        if not compare:
            return text
        change = change_from_baseline(days, day, key)
        if change is None:
            insufficient.append(key)
            return text + "（基线不足）"
        if change == 0:
            return text + "（持平）"
        return text + f"（{change:+,}{'分钟' if key == 'sleep_h' else ''}）"

    sleep = metric("sleep_h", "")
    score = metric("sleep_score", "睡眠分 ", compare=False)
    sleep_detail = stages(days.get(today.isoformat(), {}))
    if sleep_detail:
        score += " · " + sleep_detail
    ready = metric("readiness", "", "分")
    hrv = metric("hrv", "平均 HRV ", " ms")
    heart = metric("rhr", "最低静息心率 ", " bpm")
    steps = metric("steps", "", " 步", day=yesterday)
    activity = metric("activity_score", "活动分 ", day=yesterday, compare=False)
    energy = metric("active_kcal", "活动消耗 ", " kcal", day=yesterday, compare=False)
    if len(missing) == 8:
        return (f"{title(today)}\n昨夜睡眠、今日准备度、夜间 HRV / 静息心率及昨日"
                f"（{yesterday:%m-%d}）活动均暂无数据。请打开 Oura App 同步戒指后重试。", 3)
    lines = [
        title(today),
        f"昨夜睡眠（{today:%m-%d} 醒来） {sleep} · {score}",
        f"今日准备度 {ready}",
        f"夜间{hrv} · {heart}",
        f"昨日活动（{yesterday:%m-%d}） {steps} · {activity} · {energy}",
    ]
    if len(insufficient) < sum(k not in missing for k in ("sleep_h","readiness","hrv","rhr","steps")):
        lines.append("括号内为与各项此前 28 天个人中位数的差值。")
    if insufficient:
        lines.append("基线不足表示有效记录少于 7 天。")
    if missing:
        lines.append("缺项请先打开 Oura App 同步，未返回的指标暂不显示数值。")
    return "\n".join(lines), 0


def local_snapshot(today):
    """Read only a complete, same-day snapshot. No fallback from live runs."""
    path = oura.DB_PATH
    if path.is_symlink() or not path.is_file():
        raise Problem("本机没有可用的同步记录。", 3)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as con:
        if con.execute("SELECT kind FROM origin").fetchall() != [("oura",)]:
            raise Problem("数据来源不符，已停止生成。", 4)
        rows = con.execute("SELECT endpoint, last_day, synced_at FROM sync_state").fetchall()
        if ({r[0] for r in rows} != set(oura.COLUMNS) or len({r[2] for r in rows}) != 1
                or any(r[1] != str(today) or dt.datetime.fromisoformat(r[2]).astimezone(oura.BEIJING).date() != today
                       for r in rows)):
            raise Problem("本机没有今天的完整同步记录。", 3)
        return report.build_daily(con)


def run(today, *, local=False):
    with oura.exclusive():
        if local:
            days = local_snapshot(today)
        else:
            session = Session(Keychain())
            with closing(oura.db()) as con:
                oura.sync(con, session, today)
                days = report.build_daily(con)
        text, status = summary(days, today)
        try:
            panel = daily_panel(days, today) if status == 0 else None
            report.build_dashboard(days, today=today, panel=panel)
            mon = today - dt.timedelta(days=today.weekday() + 7)
            report.weekly(days, mon, mon + dt.timedelta(days=6))
        except Exception:
            text += "\n本次本地看板或周报未能更新，请核对文件日期。"
            status = 6
        return text, status


def main(*, local=False):
    os.umask(0o077)
    today = oura.now().date()
    try:
        message, status = run(today, local=local)
    except Problem as exc:
        message, status = title(today) + "\n" + str(exc), exc.status
    except (Exception, KeyboardInterrupt):
        message, status = title(today) + "\n本次处理未完成，未使用旧记录或演示数据。", 4
    print(message, flush=True)
    return status


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--local", action="store_true", help="仅重绘本机今日已同步的报告，不访问网络或钥匙串")
    raise SystemExit(main(local=parser.parse_args().local))
