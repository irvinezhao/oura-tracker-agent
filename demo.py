#!/usr/bin/env python3
"""
Try both report layouts with synthetic data inside demo_data/ only.

    python3 demo.py          # build the demo dashboard
    python3 demo.py --open   # ...and open it in the browser (macOS)

Your real database (data/oura.db) is never touched.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import random
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import oura_sync  # noqa: E402
import presentation  # noqa: E402
import report     # noqa: E402

DAYS = 200


def make_db(path: Path, seed: int = 7) -> None:
    if path != ROOT / "demo_data" / "demo.db" or path.parent.is_symlink():
        raise ValueError("仅允许使用隔离的演示目录")
    con = oura_sync.db(path, demo=True)
    con.execute("DELETE FROM records")
    r = random.Random(seed)
    today = oura_sync.now().date()
    start = today - dt.timedelta(days=DAYS)
    now = dt.datetime.now().isoformat(timespec="seconds")
    fitness = 0.0

    def put(ep, rid, day, obj):
        con.execute("INSERT OR REPLACE INTO records VALUES (?,?,?,?,?)", (ep, rid, day, json.dumps(obj), now))

    for i in range(DAYS + 1):
        d = start + dt.timedelta(days=i)
        ds, prev = d.isoformat(), d - dt.timedelta(days=1)
        weekend = prev.weekday() >= 5
        coffee = r.random() < 0.35
        alcohol = r.random() < (0.3 if weekend else 0.08)
        workout = r.random() < 0.45
        fitness = min(6.0, fitness + 0.03)          # slow improvement over the months
        if r.random() < 0.03:
            continue                                # ring not worn

        bed = dt.datetime.combine(prev, dt.time(23, 5)) + dt.timedelta(minutes=r.gauss(35 if weekend else 10, 35))
        total = 7.0 * 3600 + r.gauss(0, 2300) - (2000 if alcohol else 0)
        wake = bed + dt.timedelta(seconds=total + 2200)
        hrv = 48 + fitness + r.gauss(0, 6) - (11 if alcohol else 0)
        rhr = 55 - fitness * 0.4 + r.gauss(0, 1.8) + (4 if alcohol else 0)
        sleep_score = int(max(40, min(96, 76 + (total - 7 * 3600) / 900 + r.gauss(0, 4) - (6 if alcohol else 0))))
        readiness = int(max(35, min(97, 76 + (hrv - 52) * 0.7 - (rhr - 53) * 1.2 + r.gauss(0, 4))))

        put("sleep", f"s{i}", ds, {
            "id": f"s{i}", "day": ds, "type": "long_sleep",
            "bedtime_start": bed.isoformat() + "+08:00", "bedtime_end": wake.isoformat() + "+08:00",
            "total_sleep_duration": total, "deep_sleep_duration": total * r.uniform(.15, .21),
            "rem_sleep_duration": total * r.uniform(.19, .25), "light_sleep_duration": total * .58,
            "awake_time": 2200, "time_in_bed": total + 2200, "efficiency": int(r.gauss(88, 3)),
            "latency": 600 + (720 if coffee else 0) + r.gauss(0, 120),
            "average_hrv": hrv, "lowest_heart_rate": rhr, "average_heart_rate": rhr + 6, "average_breath": 14.4 + r.gauss(0, .3)})
        put("daily_sleep", f"ds{i}", ds, {"id": f"ds{i}", "day": ds, "score": sleep_score})
        put("daily_readiness", f"dr{i}", ds, {"id": f"dr{i}", "day": ds, "score": readiness,
                                              "temperature_deviation": r.gauss(0, .18) + (.35 if alcohol else 0), "contributors": {}})
        put("daily_activity", f"da{i}", ds, {"id": f"da{i}", "day": ds, "score": int(r.gauss(80, 8)),
                                             "steps": int(max(1500, r.gauss(8200, 2600))), "active_calories": int(max(80, r.gauss(420, 150))),
                                             "high_activity_time": 900 if workout else 120, "medium_activity_time": r.randint(1200, 3000),
                                             "sedentary_time": 30000})
        put("daily_stress", f"st{i}", ds, {"id": f"st{i}", "day": ds, "stress_high": r.randint(0, 7200), "recovery_high": r.randint(0, 7200)})
        if workout:
            h = r.choice([7, 12, 18, 21])
            st = dt.datetime.combine(d, dt.time(h, 0))
            put("workout", f"w{i}", ds, {"id": f"w{i}", "day": ds, "activity": r.choice(["running", "strength_training", "cycling"]),
                                         "start_datetime": st.isoformat() + "+08:00",
                                         "end_datetime": (st + dt.timedelta(minutes=r.randint(30, 70))).isoformat() + "+08:00"})
        for flag, code in ((coffee, "tag_generic_caffeine"), (alcohol, "tag_generic_alcohol")):
            if flag:  # tag on the evening before this night's sleep
                put("enhanced_tag", f"t{code}{i}", prev.isoformat(),
                    {"id": f"t{code}{i}", "tag_type_code": code, "start_day": prev.isoformat()})
    con.commit()
    con.close()


def main() -> None:
    ap = argparse.ArgumentParser(description="Build a demo dashboard from synthetic data")
    ap.add_argument("--open", action="store_true")
    args = ap.parse_args()

    db = ROOT / "demo_data" / "demo.db"
    db.parent.mkdir(exist_ok=True)
    make_db(db)

    report.REPORT_DIR = ROOT / "demo_data" / "reports"
    import sqlite3
    con = sqlite3.connect(db)
    D = report.build_daily(con)
    con.close()
    report.private_dir(report.REPORT_DIR)
    mon, sun = report.week_bounds(None)
    report.atomic_write(report.REPORT_DIR / "weekly_demo.md", "仅供演示 · 合成数据\n\n" + report.build_report(D, mon, sun))
    now = oura_sync.now()
    out = report.build_dashboard(D, demo=True, today=now.date())
    phone = report.REPORT_DIR / "mobile_demo.html"
    report.atomic_write(phone, presentation.mobile_html(D, now.date(), now.hour, demo=True))
    print(f"Demo mobile → {phone}")
    print(f"Demo dashboard → {out}")
    if args.open and sys.platform == "darwin":
        subprocess.run(["open", str(out)])


if __name__ == "__main__":
    os.umask(0o077)
    main()
