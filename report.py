#!/usr/bin/env python3
"""
Build the weekly report (Markdown) and the local dashboard (HTML) from data/oura.db.

Usage:
    python3 report.py                  # report for the last complete week (Mon–Sun) + dashboard
    python3 report.py --week 2020-W52  # a specific ISO week
    python3 report.py --dashboard-only
    python3 report.py --open           # open the dashboard in the browser afterwards

Standard library only.
"""
from __future__ import annotations

import argparse
import presentation
import datetime as dt
import json
import math
import os
import tempfile
import hashlib
import base64
import re
from oura_sync import BEIJING, now, private_dir, exclusive
import random
import sqlite3
import statistics as st
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "data" / "oura.db"
REPORT_DIR = ROOT / "reports"
TEMPLATE = ROOT / "dashboard_template.html"
CONFIG_PATH = ROOT / "config.json"


def display_name() -> str:
    """Read only the optional display name. No OAuth credentials belong here."""
    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    name = config.get("name") if isinstance(config, dict) else None
    return name.strip()[:40] if isinstance(name, str) else ""


def html_escape(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")

BASELINE_DAYS = 60     # personal baseline window
EXPERIMENT_DAYS = 180  # window for tag / behaviour comparisons
MIN_N = 4              # min days per group for a comparison


# ================================================================ loading
def load(con: sqlite3.Connection, endpoint: str) -> list[dict]:
    return [json.loads(r[0]) for r in
            con.execute("SELECT json FROM current_records WHERE endpoint=? ORDER BY day,id", (endpoint,))]


def parse_ts(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    try:
        ts = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        return ts.astimezone(BEIJING) if ts.tzinfo else None
    except ValueError:
        return None


def clock_hours(ts: dt.datetime | None) -> float | None:
    """Local clock time as hours since 18:00 of the previous evening (so 23:30 → 5.5, 07:00 → 13)."""
    if ts is None:
        return None
    h = ts.hour + ts.minute / 60
    return h - 18 if h >= 18 else h + 6


def build_daily(con: sqlite3.Connection) -> dict[str, dict]:
    D: dict[str, dict] = defaultdict(dict)

    # Do not use naps, deleted sessions, or another wake date as the main night.
    best: dict[str, dict] = {}
    naps: dict[str, int] = defaultdict(int)
    for s in load(con, "sleep"):
        day = s.get("day")
        if not day:
            continue
        if s.get("type") != "long_sleep":
            if s.get("type") in ("sleep", "late_nap"):
                naps[day] += s.get("total_sleep_duration") or 0
            continue
        wake = parse_ts(s.get("bedtime_end"))
        if not wake or wake.date().isoformat() != day:
            continue
        cur = best.get(day)
        if cur is None or (s.get("total_sleep_duration") or 0) > (cur.get("total_sleep_duration") or 0):
            best[day] = s
    for day, s in best.items():
        d = D[day]
        hrs = lambda k: (s.get(k) or 0) / 3600 if s.get(k) is not None else None
        d.update({
            "sleep_h": hrs("total_sleep_duration"),
            "deep_h": hrs("deep_sleep_duration"),
            "rem_h": hrs("rem_sleep_duration"),
            "light_h": hrs("light_sleep_duration"),
            "awake_h": hrs("awake_time"),
            "in_bed_h": hrs("time_in_bed"),
            "efficiency": s.get("efficiency"),
            "latency_min": (s["latency"] / 60) if s.get("latency") is not None else None,
            "hrv": s.get("average_hrv"),
            "rhr": s.get("lowest_heart_rate"),
            "avg_hr": s.get("average_heart_rate"),
            "resp": s.get("average_breath"),
            "bed_clock": clock_hours(parse_ts(s.get("bedtime_start"))),
            "wake_clock": clock_hours(parse_ts(s.get("bedtime_end"))),
        })
        if d.get("bed_clock") is not None and d.get("wake_clock") is not None:
            d["mid_clock"] = (d["bed_clock"] + d["wake_clock"]) / 2
    for day, sec in naps.items():
        D[day]["nap_h"] = sec / 3600

    for r in load(con, "daily_sleep"):
        D[r["day"]]["sleep_score"] = r.get("score")
    for r in load(con, "daily_readiness"):
        d = D[r["day"]]
        d["readiness"] = r.get("score")
        d["temp_dev"] = r.get("temperature_deviation")
        c = r.get("contributors") or {}
        d["hrv_balance"] = c.get("hrv_balance")
    for r in load(con, "daily_activity"):
        d = D[r["day"]]
        d["activity_score"] = r.get("score")
        d["steps"] = r.get("steps")
        d["active_kcal"] = r.get("active_calories")
        hi, med = r.get("high_activity_time"), r.get("medium_activity_time")
        d["mvpa_min"] = (hi + med) / 60 if None not in (hi, med) else None
        d["sedentary_h"] = (r.get("sedentary_time") or 0) / 3600 if r.get("sedentary_time") is not None else None
    for r in load(con, "daily_stress"):
        d = D[r["day"]]
        d["stress_high_min"] = (r["stress_high"] / 60) if r.get("stress_high") is not None else None
        d["recovery_high_min"] = (r["recovery_high"] / 60) if r.get("recovery_high") is not None else None
    for r in load(con, "daily_resilience"):
        D[r["day"]]["resilience"] = r.get("level")
    for r in load(con, "daily_spo2"):
        sp = (r.get("spo2_percentage") or {}).get("average")
        if sp:
            D[r["day"]]["spo2"] = sp
    for r in load(con, "vO2_max"):
        D[r["day"]]["vo2max"] = r.get("vo2_max")

    wk: dict[str, list] = defaultdict(list)
    for w in load(con, "workout"):
        start, end = parse_ts(w.get("start_datetime")), parse_ts(w.get("end_datetime"))
        dur = (end - start).total_seconds() / 60 if start and end else 0
        wk[w.get("day")].append({"activity": w.get("activity") or w.get("label") or "workout",
                                 "min": dur, "intensity": w.get("intensity"),
                                 "end_hour": end.hour + end.minute / 60 if end else None})
    for day, ws in wk.items():
        d = D[day]
        d["workout_min"] = sum(x["min"] for x in ws)
        d["workouts"] = ", ".join(sorted({x["activity"] for x in ws}))
        ends = [x["end_hour"] for x in ws if x["end_hour"] is not None]
        d["late_workout"] = 1 if any(h >= 20 for h in ends) else 0

    tags: dict[str, set] = defaultdict(set)
    for t in load(con, "enhanced_tag"):
        name = t.get("custom_name") or (t.get("tag_type_code") or "").replace("tag_generic_", "")
        day = t.get("start_day") or (t.get("start_time") or "")[:10]
        if name and day:
            tags[day].add(name)
    for t in load(con, "tag"):  # legacy tags
        for name in t.get("tags") or []:
            tags[t["day"]].add(name.replace("tag_generic_", ""))
    for day, s in tags.items():
        D[day]["tags"] = sorted(s)

    return dict(sorted(D.items()))


# ================================================================ stats helpers
def vals(D, days, key):
    return [D[d][key] for d in days if d in D and isinstance(D[d].get(key), (int, float))]


def mean(xs):
    return st.fmean(xs) if xs else None


def robust_sd(xs):
    if len(xs) < 5:
        return None
    med = st.median(xs)
    mad = st.median([abs(x - med) for x in xs])
    return 1.4826 * mad or (st.pstdev(xs) or None)


def circ_sd_hours(xs):
    return st.pstdev(xs) if len(xs) >= 3 else None


def day_list(start: dt.date, end: dt.date):
    return [(start + dt.timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]


def perm_test(a, b, iters=4000, seed=7):
    """Difference in means (a - b), bootstrap 95% CI and two-sided permutation p."""
    rnd = random.Random(seed)
    obs = st.fmean(a) - st.fmean(b)
    pool, na = a + b, len(a)
    hits = 0
    for _ in range(iters):
        rnd.shuffle(pool)
        if abs(st.fmean(pool[:na]) - st.fmean(pool[na:])) >= abs(obs) - 1e-12:
            hits += 1
    boots = sorted(st.fmean(rnd.choices(a, k=len(a))) - st.fmean(rnd.choices(b, k=len(b)))
                   for _ in range(2000))
    return obs, (boots[49], boots[1949]), (hits + 1) / (iters + 1)


def shift(day: str, n: int) -> str:
    return (dt.date.fromisoformat(day) + dt.timedelta(days=n)).isoformat()


def fmt(x, nd=1, unit=""):
    if x is None:
        return "—"
    return f"{x:.{nd}f}{unit}"


def fmt_clock(h):
    if h is None:
        return "—"
    t = (h + 18) % 24
    return f"{int(t):02d}:{int(round((t % 1) * 60)) % 60:02d}"


def arrow(delta, good_up=True, tol=0.0):
    if delta is None or abs(delta) <= tol:
        return "→"
    up = delta > 0
    return ("↑" if up else "↓") + ("" if up == good_up else " ⚠")


# ================================================================ analyses
METRICS = [  # key, label, unit, digits, higher_is_better
    ("sleep_h", "总睡眠", " h", 2, True),
    ("deep_h", "深睡", " h", 2, True),
    ("rem_h", "REM", " h", 2, True),
    ("efficiency", "睡眠效率", "%", 0, True),
    ("latency_min", "入睡潜伏期", " min", 0, False),
    ("hrv", "夜间 HRV", " ms", 0, True),
    ("rhr", "最低心率", " bpm", 0, False),
    ("resp", "呼吸频率", " /min", 1, False),
    ("temp_dev", "体温偏差", " °C", 2, None),
    ("sleep_score", "睡眠分", "", 0, True),
    ("readiness", "准备度", "", 0, True),
    ("activity_score", "活动分", "", 0, True),
    ("steps", "步数", "", 0, True),
    ("mvpa_min", "中高强度活动", " min", 0, True),
    ("stress_high_min", "高压力时长", " min", 0, False),
    ("recovery_high_min", "恢复时长", " min", 0, True),
]


def weekly_summary(D, wk_days, prev_days, base_days):
    rows = []
    for key, label, unit, nd, good_up in METRICS:
        w, p, b = vals(D, wk_days, key), vals(D, prev_days, key), vals(D, base_days, key)
        if not w:
            continue
        mw, mp, mb = mean(w), mean(p), mean(b)
        sd = robust_sd(b)
        z = (mw - mb) / sd if (sd and mb is not None) else None
        rows.append({"key": key, "label": label, "unit": unit, "nd": nd, "good_up": good_up,
                     "week": mw, "prev": mp, "base": mb, "z": z, "n": len(w)})
    return rows


def anomalies(D, wk_days, base_days):
    out = []
    checks = [("hrv", -1, "HRV 明显低于个人基线"), ("rhr", +1, "最低心率明显高于基线"),
              ("resp", +1, "呼吸频率高于基线")]
    for key, sign, msg in checks:
        b = vals(D, base_days, key)
        med, sd = (st.median(b), robust_sd(b)) if b else (None, None)
        if not sd:
            continue
        for d in wk_days:
            v = D.get(d, {}).get(key)
            if isinstance(v, (int, float)) and sign * (v - med) / sd >= 1.5:
                out.append((d, f"{msg}（{v:.0f}，基线 {med:.0f}）"))
    for d in wk_days:
        x = D.get(d, {})
        if isinstance(x.get("temp_dev"), (int, float)) and x["temp_dev"] >= 0.5:
            out.append((d, f"体温偏差 +{x['temp_dev']:.2f}°C"))
        if isinstance(x.get("sleep_h"), (int, float)) and x["sleep_h"] < 6:
            out.append((d, f"睡眠不足 6 小时（{x['sleep_h']:.1f} h）"))
    # consecutive low-HRV streak
    b = vals(D, base_days, "hrv")
    if len(b) >= 10:
        med = st.median(b)
        streak = best = 0
        for d in wk_days:
            v = D.get(d, {}).get("hrv")
            streak = streak + 1 if isinstance(v, (int, float)) and v < med else 0
            best = max(best, streak)
        if best >= 4:
            out.append(("本周", f"HRV 连续 {best} 天低于中位数"))
    return sorted(out)


def regularity(D, days):
    bed, wake, mid = vals(D, days, "bed_clock"), vals(D, days, "wake_clock"), vals(D, days, "mid_clock")
    res = {"bed_mean": mean(bed), "wake_mean": mean(wake),
           "bed_sd_min": circ_sd_hours(bed) * 60 if circ_sd_hours(bed) else None,
           "wake_sd_min": circ_sd_hours(wake) * 60 if circ_sd_hours(wake) else None}
    wkend = [D[d]["mid_clock"] for d in days if d in D and D[d].get("mid_clock") is not None
             and dt.date.fromisoformat(d).weekday() >= 5]
    wkday = [D[d]["mid_clock"] for d in days if d in D and D[d].get("mid_clock") is not None
             and dt.date.fromisoformat(d).weekday() < 5]
    res["social_jetlag_min"] = (mean(wkend) - mean(wkday)) * 60 if wkend and wkday else None
    return res


def compare(D, exp_days, flag_fn, outcomes, flag_label):
    """Days where flag_fn(day) is True vs False → outcome measured on the following night / next day."""
    rows = []
    yes = [d for d in exp_days if flag_fn(d) is True]
    no = [d for d in exp_days if flag_fn(d) is False]
    for okey, olabel, offset, good_up in outcomes:
        a = [D[shift(d, offset)][okey] for d in yes
             if isinstance(D.get(shift(d, offset), {}).get(okey), (int, float))]
        b = [D[shift(d, offset)][okey] for d in no
             if isinstance(D.get(shift(d, offset), {}).get(okey), (int, float))]
        if len(a) < MIN_N or len(b) < MIN_N:
            continue
        diff, ci, p = perm_test(a, b)
        rows.append({"factor": flag_label, "outcome": olabel, "diff": diff, "ci": ci, "p": p,
                     "n_yes": len(a), "n_no": len(b), "good_up": good_up,
                     "base": st.fmean(b)})
    return rows


# Tag/behaviour on calendar day D affects the sleep that ends on D+1 (Oura's sleep "day" = wake day).
NIGHT_OUTCOMES = [("sleep_score", "当晚睡眠分", 1, True), ("hrv", "当晚 HRV", 1, True),
                  ("rhr", "当晚最低心率", 1, False), ("deep_h", "当晚深睡(h)", 1, True),
                  ("latency_min", "入睡潜伏期", 1, False), ("readiness", "次日准备度", 1, True)]


def experiments(D, exp_days):
    rows = []
    # 1) user tags
    counts = defaultdict(int)
    for d in exp_days:
        for t in D.get(d, {}).get("tags", []):
            counts[t] += 1
    tagged_any = [d for d in exp_days if D.get(d, {}).get("tags")]
    for tag, n in sorted(counts.items(), key=lambda x: -x[1]):
        if n < MIN_N:
            continue
        rows += compare(D, exp_days, lambda d, t=tag: t in D.get(d, {}).get("tags", []),
                        NIGHT_OUTCOMES, f"标签「{tag}」")
    # 2) derived behaviours — no tagging needed
    bed = vals(D, [shift(d, 1) for d in exp_days], "bed_clock")
    if len(bed) >= 20:
        late_cut = st.median(bed) + 1.0

        def late(d):
            v = D.get(shift(d, 1), {}).get("bed_clock")
            return None if v is None else v >= late_cut
        rows += compare(D, exp_days, late, [(k, l, o, g) for k, l, o, g in NIGHT_OUTCOMES if k != "latency_min"],
                        f"比平时晚睡 ≥1h（{fmt_clock(late_cut)} 后）")

    kcal = vals(D, exp_days, "active_kcal")
    if len(kcal) >= 20:
        q = sorted(kcal)
        hi_cut, lo_cut = q[int(len(q) * 2 / 3)], q[int(len(q) / 3)]

        def high_act(d):
            v = D.get(d, {}).get("active_kcal")
            if v is None:
                return None
            return True if v >= hi_cut else (False if v <= lo_cut else None)
        rows += compare(D, exp_days, high_act, NIGHT_OUTCOMES, f"高活动日（≥{hi_cut:.0f} kcal，对比低活动日）")

    def workout(d):
        x = D.get(d, {})
        return (x.get("workout_min") or 0) > 0 if d in D else None
    rows += compare(D, exp_days, workout, NIGHT_OUTCOMES, "有训练的日子")

    def late_workout(d):
        x = D.get(d, {})
        if not x.get("workout_min"):
            return None
        return bool(x.get("late_workout"))
    rows += compare(D, exp_days, late_workout, [o for o in NIGHT_OUTCOMES if o[0] in ("hrv", "latency_min", "deep_h")],
                    "20:00 后训练（对比更早训练）")

    def stressful(d):
        v = D.get(d, {}).get("stress_high_min")
        s = vals(D, exp_days, "stress_high_min")
        if v is None or len(s) < 20:
            return None
        return v >= sorted(s)[int(len(s) * 0.75)]
    rows += compare(D, exp_days, stressful, [o for o in NIGHT_OUTCOMES if o[0] in ("hrv", "sleep_score", "latency_min")],
                    "高压力日（前 25%）")
    return rows, dict(counts), len(tagged_any)


def verdict(r):
    lo, hi = r["ci"]
    if lo > 0 or hi < 0:
        good = (r["diff"] > 0) == r["good_up"]
        strength = "较明确" if r["p"] < 0.01 else "倾向"
        return f"{strength}{'有利' if good else '不利'}"
    return "不确定"


# ================================================================ report
def week_bounds(iso_week: str | None):
    if iso_week:
        y, w = iso_week.split("-W")
        mon = dt.date.fromisocalendar(int(y), int(w), 1)
    else:
        today = now().date()
        mon = today - dt.timedelta(days=today.weekday() + 7)
    return mon, mon + dt.timedelta(days=6)


def build_report(D, mon, sun) -> str:
    wk = day_list(mon, sun)
    prev = day_list(mon - dt.timedelta(days=7), sun - dt.timedelta(days=7))
    base = day_list(mon - dt.timedelta(days=BASELINE_DAYS), mon - dt.timedelta(days=1))
    exp = day_list(sun - dt.timedelta(days=EXPERIMENT_DAYS - 1), sun)
    y, w, _ = mon.isocalendar()

    L = [f"# Oura 周报 · {y}-W{w:02d}（{mon:%m/%d} – {sun:%m/%d}）", ""]
    have = [d for d in wk if d in D]
    if not have:
        return "\n".join(L + ["本周没有数据。"])
    L.append(f"_北京时间 {now():%Y-%m-%d %H:%M} 生成，本周有数据的天数：{len(have)}/7。"
             f"基线 = 本周之前 {BASELINE_DAYS} 天。_\n")

    rows = weekly_summary(D, wk, prev, base)
    L += ["## 1. 本周概览", "",
          "| 指标 | 本周均值 | 上周 | 个人基线 | 相对基线 |", "|---|---:|---:|---:|---|"]
    for r in rows:
        d = (r["week"] - r["base"]) if r["base"] is not None else None
        tol = 0.25 * (robust_sd(vals(D, base, r["key"])) or 0)
        a = arrow(d, r["good_up"], tol) if r["good_up"] is not None else ("↑" if d and d > 0.1 else "↓" if d and d < -0.1 else "→")
        if d is None:
            a = "—"
        z = f"{r['z']:+.1f}σ" if r["z"] is not None else ""
        L.append(f"| {r['label']} | {fmt(r['week'], r['nd'], r['unit'])} | {fmt(r['prev'], r['nd'], r['unit'])} | "
                 f"{fmt(r['base'], r['nd'], r['unit'])} | {a} {z} |")
    L.append("\n> ⚠ 表示朝不利方向偏离基线超过 0.25σ。σ 为基线期的稳健标准差（MAD）。\n")

    reg_w, reg_b = regularity(D, wk), regularity(D, base)
    L += ["## 2. 睡眠质量与作息规律", ""]
    L.append(f"- 平均入睡 **{fmt_clock(reg_w['bed_mean'])}**（基线 {fmt_clock(reg_b['bed_mean'])}），"
             f"平均起床 **{fmt_clock(reg_w['wake_mean'])}**（基线 {fmt_clock(reg_b['wake_mean'])}）")
    L.append(f"- 入睡时间波动 ±{fmt(reg_w['bed_sd_min'], 0)} 分钟，起床时间波动 ±{fmt(reg_w['wake_sd_min'], 0)} 分钟"
             f"（基线 ±{fmt(reg_b['bed_sd_min'], 0)} / ±{fmt(reg_b['wake_sd_min'], 0)}）。")
    if reg_b["social_jetlag_min"] is not None:
        L.append(f"- 社交时差（周末 vs 工作日睡眠中点，近 {BASELINE_DAYS} 天）：{reg_b['social_jetlag_min']:+.0f} 分钟")
    sw = vals(D, wk, "sleep_h")
    if sw:
        short = sum(1 for x in sw if x < 7)
        L.append(f"- 本周 {short}/{len(sw)} 晚睡眠 < 7 小时")
    deep, rem, tot = mean(vals(D, wk, "deep_h")), mean(vals(D, wk, "rem_h")), mean(sw)
    if deep and rem and tot:
        L.append(f"- 睡眠结构：深睡 {deep / tot:.0%}，REM {rem / tot:.0%}")
    L.append("")

    L += ["## 3. 恢复与压力", ""]
    an = anomalies(D, wk, base)
    if an:
        L += [f"- **{d}**：{m}" for d, m in an]
    else:
        L.append("- 可用记录中未标出偏离项，缺测和基线不足的指标不参与判断。")
    hb = vals(D, wk, "hrv")
    if len(hb) >= 3:
        slope = (hb[-1] - hb[0]) / max(1, len(hb) - 1)
        L.append(f"- 周内 HRV 走势：{hb[0]:.0f} → {hb[-1]:.0f} ms（约 {slope:+.1f} ms/天）")
    L.append("")

    L += ["## 4. 活动与训练", ""]
    workouts = vals(D, wk, "workout_min")
    if workouts:
        L.append(f"- 有记录的训练共 {sum(workouts):.0f} 分钟")
    else:
        L.append("- 未读取独立训练记录。")
    mv = vals(D, wk, "mvpa_min")
    L.append(f"- 日均步数 {fmt(mean(vals(D, wk, 'steps')), 0)}，日均中高强度活动 {fmt(mean(mv), 0)} 分钟。")
    if mv:
        L.append(f"- 本周中高强度活动合计 {sum(mv):.0f} 分钟，有记录 {len(mv)} 天。")
    L.append("")

    rows, tag_counts, n_tagged = experiments(D, exp)
    L += [f"## 5. 行为实验（近 {EXPERIMENT_DAYS} 天）", "",
          "把某个行为出现的日子和没出现的日子对比，看当晚睡眠 / 次日恢复的差异。"
          "差值 = 有该行为 − 没有；区间是 95% bootstrap 置信区间；p 为置换检验。", ""]
    sig = [r for r in rows if verdict(r) != "不确定"]
    if sig:
        L += ["| 因素 | 结果指标 | 差值 | 95% CI | p | n(有/无) | 判断 |", "|---|---|---:|---|---:|---|---|"]
        for r in sorted(sig, key=lambda r: r["p"]):
            L.append(f"| {r['factor']} | {r['outcome']} | {r['diff']:+.2f} | [{r['ci'][0]:+.2f}, {r['ci'][1]:+.2f}] | "
                     f"{r['p']:.2f} | {r['n_yes']}/{r['n_no']} | {verdict(r)} |")
        L.append(f"\n其余 {len(rows) - len(sig)} 项对比没有看到明显差异（完整列表见仪表盘）。")
    elif rows:
        L.append(f"做了 {len(rows)} 项对比，暂时都没有看到明显差异（完整列表见仪表盘）。")
    else:
        L.append("数据量还不够（每组至少需要 4 天）。")
    L += ["", f"> 同时做了 {len(rows)} 项对比，按 5% 的水平本来就会有约 {len(rows) * 0.05:.0f} 项纯属巧合，"
          "所以只把 p < 0.01 标为「较明确」，「倾向」需要更多数据确认。", "",
          "> 以上只反映相关性，不能推断因果或用于诊断。"]
    if tag_counts:
        L.append(f"\n近 {EXPERIMENT_DAYS} 天标签使用情况：" +
                 "、".join(f"{k}×{v}" for k, v in sorted(tag_counts.items(), key=lambda x: -x[1])))
    else:
        L.append("\n未读取标签，仅比较可用数据中的习惯。")
    L.append("")

    L += ["## 6. 每日明细", "",
          "| 日期 | 睡眠 | 深睡 | REM | 效率 | 入睡 | 起床 | HRV | 最低心率 | 体温Δ | 准备度 | 步数 | 训练 | 标签 |",
          "|---|---:|---:|---:|---:|---|---|---:|---:|---:|---:|---:|---|---|"]
    for d in wk:
        x = D.get(d, {})
        wd = "一二三四五六日"[dt.date.fromisoformat(d).weekday()]
        L.append(f"| {d[5:]} 周{wd} | {fmt(x.get('sleep_h'), 1)} | {fmt(x.get('deep_h'), 1)} | {fmt(x.get('rem_h'), 1)} | "
                 f"{fmt(x.get('efficiency'), 0)} | {fmt_clock(x.get('bed_clock'))} | {fmt_clock(x.get('wake_clock'))} | "
                 f"{fmt(x.get('hrv'), 0)} | {fmt(x.get('rhr'), 0)} | {fmt(x.get('temp_dev'), 2)} | "
                 f"{fmt(x.get('readiness'), 0)} | {fmt(x.get('steps'), 0)} | {x.get('workouts') or ''} | "
                 f"{'、'.join(x.get('tags', []))} |")
    L += ["", "_注：Oura 的睡眠按“醒来那天”记日期，所以 周二 那行的睡眠是周一晚上到周二早上。_", ""]
    return "\n".join(L)


# ================================================================ dashboard
DASH_KEYS = ["sleep_h", "deep_h", "rem_h", "light_h", "efficiency", "latency_min", "hrv", "rhr", "resp",
             "temp_dev", "sleep_score", "readiness", "activity_score", "steps", "mvpa_min", "active_kcal",
             "workout_min", "workouts", "stress_high_min", "recovery_high_min", "bed_clock", "wake_clock", "tags"]


def atomic_write(path, content):
    private_dir(path.parent)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
            f.close()
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def weekly(D, mon, sun):
    md = build_report(D, mon, sun)
    y, w, _ = mon.isocalendar()
    out = REPORT_DIR / "weekly" / f"{y}-W{w:02d}.md"
    private_dir(REPORT_DIR)
    atomic_write(out, md)
    atomic_write(REPORT_DIR / "latest_weekly.md", md)
    return out


def build_dashboard(D, *, demo=False, today=None, panel=None) -> Path:
    if demo and panel is not None:
        raise ValueError("演示数据不可生成推送页")
    generated = now()
    target = today or generated.date()
    days = sorted(d for d in D if d <= target.isoformat())
    if days:
        first = dt.date.fromisoformat(days[0])
        days = day_list(first, target)
    series = {"days": days}
    for k in DASH_KEYS:
        series[k] = [D.get(d, {}).get(k) for d in days]
    end = target
    exp_rows, _, _ = experiments(D, day_list(end - dt.timedelta(days=EXPERIMENT_DAYS - 1), end)) if days else ([], 0, 0)
    for r in exp_rows:
        r["verdict"] = verdict(r)
    exp_rows.sort(key=lambda r: (r["verdict"] == "不确定", r["p"]))
    payload = {"series": series, "experiments": exp_rows,
               "generated": generated.strftime("%Y-%m-%d %H:%M")}
    payload["demo"] = demo
    name = "演示" if demo else display_name()
    payload["name"] = name
    chart = (ROOT / "vendor/chart.umd.js").read_bytes()
    if hashlib.sha256(chart).hexdigest() != "fed6a739f8d0f0687174de6cd14745fc0fc7809144ab113d22908a26bf0d7fea":
        raise ValueError("本地图表库校验未通过")
    script = chart.decode().split("//# sourceMappingURL=")[0]
    label = "演示数据 · 非本人记录" if demo else "Oura 摘要"
    board = presentation.fill(TEMPLATE.read_text(encoding="utf-8"),
                              presentation.components(D, target, generated.hour, mobile=False, name=name))
    html = (board.replace("__LABEL__", label).replace("__VIEW__", "dashboard")
            .replace("__WEEKLY__", "weekly_demo.md" if demo else "latest_weekly.md")
            .replace("/*__DATA__*/null", json.dumps(payload, ensure_ascii=False, allow_nan=False).replace("<", "\\u003c"))
            .replace("/*__CHART__*/", script))
    hashes = ["'sha256-" + base64.b64encode(hashlib.sha256(block.encode()).digest()).decode() + "'"
              for block in re.findall(r"<script>(.*?)</script>", html, re.S)]
    if len(hashes) != 2:
        raise ValueError("看板脚本异常")
    html = html.replace("__SCRIPTS__", " ".join(hashes), 1)
    out = REPORT_DIR / "dashboard.html"
    atomic_write(out, html)
    if panel is not None:
        if (not today or not days or days[-1] != today.isoformat()
                or f'data-date="{today}"' not in panel or 'data-view="daily"' not in panel):
            raise ValueError("日报页面日期或模板不匹配")
        atomic_write(REPORT_DIR / "daily.html", panel)
    return out


# ================================================================ main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--week", help="ISO 周，例如 2020-W52；默认上一个完整周")
    ap.add_argument("--dashboard-only", action="store_true")
    ap.add_argument("--open", action="store_true", help="生成后在浏览器打开仪表盘")
    args = ap.parse_args()

    if not DB_PATH.exists():
        sys.exit("还没有数据库，先运行 python3 oura_sync.py sync")
    con = sqlite3.connect(DB_PATH)
    if con.execute("SELECT kind FROM origin").fetchall() != [("oura",)]:
        sys.exit("数据来源不符，拒绝生成真实报告。")
    D = build_daily(con)
    con.close()

    if not args.dashboard_only:
        mon, sun = week_bounds(args.week)
        out = weekly(D, mon, sun)
        print(f"周报 → {out}")
    dash = build_dashboard(D)
    print(f"仪表盘 → {dash}")
    if args.open and sys.platform == "darwin":
        subprocess.run(["open", str(dash)])


if __name__ == "__main__":
    os.umask(0o077)
    with exclusive():
        main()
