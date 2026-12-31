"""Shared measurements for two local views. The phone page contains no history payload."""
from __future__ import annotations

import datetime as dt
import json
import re
from html import escape
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parent
BASE_DAYS, MIN_DAYS = 28, 7
DAY = dt.timedelta(days=1)
DOG = json.loads((ROOT / "puppy.json").read_text(encoding="utf8"))
UNITS = {"sleep_h": "分钟", "readiness": "分", "hrv": "ms", "rhr": "bpm",
         "steps": "步", "activity_score": "分", "active_kcal": "kcal"}


# Local, original pictograms. Each sits beside a text label.
PICTOGRAMS = {
    "bed": '<path fill="currentColor" stroke="none" d="M2 5a1.2 1.2 0 0 1 2.4 0v8h17V9.5a1.3 1.3 0 0 1 2.6 0V19a1.3 1.3 0 0 1-2.6 0v-2.1h-17V19a1.2 1.2 0 0 1-2.4 0ZM6 8.1A1.1 1.1 0 0 1 7.1 7H10a1 1 0 0 1 1 1v3.6H6ZM12.3 7.1h4.1a4 4 0 0 1 4 4.1v.4h-8.1Z"/>',
    "pulse": '<path d="M1.5 12.5h5l3.1-8.8 4.6 16.6 3.4-10.8 1.9 3h3"/>',
    "heart": '<path fill="currentColor" stroke="none" d="M12 21.5C8 18.2 1 13.3 1 7.7 1 1.5 8.7.1 12 5.1 15.3.1 23 1.5 23 7.7c0 5.6-7 10.5-11 13.8Z"/>',
    "sun": '<circle cx="12" cy="12" r="5" fill="currentColor" stroke="none"/><path d="M12 1v2m0 18v2M1 12h2m18 0h2M4 4l1.5 1.5m13 13L20 20M4 20l1.5-1.5m13-13L20 4"/>',
    "walk": '<circle fill="currentColor" stroke="none" cx="14" cy="3" r="2.5"/><path stroke-width="2.7" d="M5 13l1-4 5-2 3.5 1 2 4 4 1M13 8l-2.5 6 4 3 1.5 5M10.5 14l-2 5L5 22"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 6.5v6l4 2.5"/>',
    "scores": '<circle cx="12" cy="12" r="9.5"/><circle cx="12" cy="12" r="5.4"/><circle cx="12" cy="12" r="1.4"/>',
    "calendar": '<rect x="2.5" y="4" width="19" height="17" rx="4"/><path d="M7 2v4m10-4v4M3 9h18M7 13h.5m4.5 0h.5m4.5 0h.5M7 17h.5m4.5 0h.5"/>',
    "week": '<rect x="4" y="2" width="16" height="20" rx="3.2"/><path d="M8 7h8m-8 4h6m-6 4h8"/>',
    "data": '<rect x="2" y="3.5" width="20" height="17" rx="3"/><path d="M2 9h20M2 15h20M9 9v11"/>',
    "theme": '<circle cx="12" cy="12" r="9.5"/><path fill="currentColor" stroke="none" d="M12 2.5a9.5 9.5 0 1 1 0 19Z"/>',
    "trend": '<path d="M3 18l5-6 4 3 8-9m-6 0h6v6"/>',
    "next": '<path d="m9 5 7 7-7 7"/>',
    "close": '<path d="m6 6 12 12M6 18 18 6"/>',
    "temp": '<path d="M9 14V5a3 3 0 0 1 6 0v9a4.5 4.5 0 1 1-6 0ZM12 11v6"/>',
}


def icon(name):
    return (f'<svg class="symbol {name}" viewBox="0 0 24 24" aria-hidden="true">'
            f'{PICTOGRAMS[name]}</svg>')


def history(days, day, key, count):
    return [(day - DAY * n, days.get(str(day - DAY * n), {}).get(key))
            for n in reversed(range(count))]


def baseline(days, day, key):
    values = [v for _, v in history(days, day - DAY, key, BASE_DAYS)
              if isinstance(v, (float, int))]
    return median(values) if len(values) >= MIN_DAYS else None


def change_from_baseline(days, day, key):
    value = days.get(str(day), {}).get(key)
    base = baseline(days, day, key)
    if value is not None and base is not None:
        return round((value - base) * (60 if key == "sleep_h" else 1))


def duration(minutes):
    if minutes is None:
        return "待同步"
    h, m = divmod(round(minutes), 60)
    return f"{h} 小时 {m:02d} 分" if h else f"{m} 分钟"


def delta(diff, key):
    if diff is None:
        return "基线不足"
    if not diff:
        return "持平"
    if key == "sleep_h":
        return ("少睡 " if diff < 0 else "多睡 ") + duration(abs(diff))
    return f"{diff:+,} {UNITS[key]}"


def focus(changes, night):
    # Editorial scale per metric, only for ranking changes. No health score or risk label.
    scales = {"sleep_h": 60, "readiness": 8, "hrv": 10, "rhr": 5, "steps": 3000}
    ranked = [(abs(changes[k]) / size, k) for k, size in scales.items() if changes[k]]
    if not ranked:
        if night.get("sleep_h") is None:
            return "昨夜主睡眠待同步", "打开 Oura App，让戒指完成同步。"
        if all(changes[k] == 0 for k in scales):
            return "今天的读数和平时相近", "按熟悉的节奏安排今天。"
        return "今天先看已同步的记录", "每项至少有 7 天历史记录才能比较。"
    _, key = max(ranked, key=lambda item: item[0])
    diff = changes[key]
    high = diff > 0
    if key == "sleep_h":
        return ("昨夜比平时" + delta(diff, key),
                "留意今天的精神状态，看看多睡一会儿有什么变化。" if high else
                "今天的安排松一点，晚上早点休息。")
    label, up, down, more, less = {
        "readiness": ("今日准备度", "高", "低", "把最想完成的事放在精力好的时段。", "今天的安排松一点，给休息留些时间。"),
        "hrv": ("夜间 HRV", "高", "低", "记下昨晚的作息，过几天再看趋势。", "留意接下来几晚的变化，按体感安排今天。"),
        "rhr": ("夜间最低心率", "高", "低", "今天按体感安排活动，明早再看变化。", "留意睡醒时的感受，结合几晚的记录看。"),
        "steps": ("昨日步数", "多", "少", "出门时按自己的节奏走，累了就歇一会儿。", "有空的话，饭后出去走一小段。"),
    }[key]
    return f"{label}比平时{up if high else down} {abs(diff):,} {UNITS[key]}", more if high else less


def puppy(hour, night, changes):
    sleepy = hour >= 21 or hour < 6 or (changes["sleep_h"] or 0) <= -60
    active = (night.get("readiness") or 0) >= 85 and hour < 18
    pose = "l" if sleepy else "h" if active else "m"
    # Reuse the three original pixel maps. Runs share one path per color.
    paths = {code: [] for code in DOG["palette"]}
    for y, row in enumerate(DOG[pose]):
        for m in re.finditer(r"(\w)\1*", row):
            paths[m[1]].append(f"M{m.start()} {y}h{len(m[0])}v1H{m.start()}Z")
    pixels = "".join(f'<path fill="{DOG["palette"][k]}" d="{"".join(parts)}"/>'
                     for k, parts in paths.items() if parts)
    sky = ('<path d="M33 1a4 4 0 1 0 4 5 5 5 0 0 1-4-5Z"/>' if sleepy else
           '<circle cx="34" cy="4" r="3" fill="var(--gold)"/>')
    return f"""<svg class="puppy pose-{pose}" viewBox="0 0 42 34" aria-hidden="true">
      <ellipse cx="21" cy="30" rx="14" ry="1.6" fill="var(--shadow)"/>
      <g fill="var(--sky)">{sky}<path class="stars" d="M8 4l.5 1.5L10 6l-1.5.5L8 8l-.5-1.5L6 6l1.5-.5Z M38 14l.4 1.6L40 16l-1.6.4L38 18l-.4-1.6L36 16l1.6-.4Z"/>
      <circle cx="4" cy="15" r=".38"/><circle cx="22" cy="1" r=".35"/><circle cx="38" cy="24" r=".4"/></g>
      <g transform="translate(6 3)" shape-rendering="crispEdges"><g class="pup-body">{pixels}</g></g></svg>"""


def sleep_number(value):
    if value is None:
        return '<span class="pending">待同步</span>'
    h, m = divmod(round(value * 60), 60)
    return (f'<span class="duration{" long" if h >= 10 else ""}" aria-label="{h} 小时 {m:02d} 分">'
            f'{h}<small>小时</small>{m:02d}<small>分</small></span>')


def bar_chart(days, day, key, count):
    entries = history(days, day, key, count)
    base = baseline(days, day, key)
    values = [v for _, v in entries if v is not None]
    if not values:
        return "", '<span class="absent">该时段暂无记录</span>'
    top = max([1, base or 0] + values)
    def reading(v):
        if v is None:
            return "缺测"
        return duration(v * 60) if key == "sleep_h" else f"{v:,.0f} 步"

    legend = ('<span class="ref">基线 ' + reading(base) + '</span>'
              if base is not None else '<span>基线不足</span>')
    bars = []
    for d, v in entries:
        height = (v or 0) * 80 / top
        title = f"{d:%m/%d} {reading(v)}"
        latest = d == day
        mark = "—" if v is None else "0" if not v else ""
        if (latest and key == "sleep_h" and count == 7 and len(values) == count
                and v == min(values) and values.count(v) == 1):
            mark = "最短"
        elif latest and v:
            mark = "昨夜" if key == "sleep_h" else "昨日"
        # Keep the label clear of the reference rule even for nearly equal values.
        label_y = height
        if base is not None and height <= base * 80 / top < height + 16:
            label_y = base * 80 / top
        stamp = f"{d.day:02d}"
        bars.append(f'<span class="bar" role="img" title="{title}" aria-label="{title}"'
                    f' data-current="{str(latest).lower()}">'
                    f'<i style="height:{height:.2f}%"></i>'
                    f'<em style="bottom:{label_y:.2f}%">{mark}</em>'
                    f'<span>{stamp}</span></span>')
    line = f'<span class="guide" style="bottom:{base * 80 / top:.2f}%"></span>' if base is not None else ""
    return legend, f'<span class="bars">{"".join(bars)}{line}</span>'


def sparkline(days, day, key, count=14):
    points = history(days, day, key, count)
    base = 0 if key == "temp_dev" else baseline(days, day, key)
    values = [v for _, v in points if v is not None]
    if not values:
        return '<span class="no-series">暂无记录</span>'
    if base is not None:
        values.append(base)
    low, high = min(values), max(values)
    def y(v):
        return round(43 - 36 * (v-low)/(high-low), 2) if high > low else 25
    width = 16 + (count - 1) * 18
    svg = [f'<svg class="spark" viewBox="0 0 {width} 50" aria-hidden="true">']
    if base is not None:
        svg.append(f'<path class="dashed" d="M0 {y(base)}H{width}"/>')
    path, dots, move = [], [], "M"
    for i, (_, v) in enumerate(points):
        if v is None:
            move = "M"
            continue
        x = 8 + i * 18
        path.append(f"{move}{x} {y(v)}")
        dots.append(f'<circle cx="{x}" cy="{y(v)}" r="{5 if i == count - 1 else 1.8}"/>')
        move = "L"
    svg.append(f'<path d="{"".join(path)}"/>{"".join(dots)}</svg>')
    return "".join(svg)


def measure(value, unit="", digits=0):
    if value is None:
        return '<span class="pending">待同步</span>'
    reading = f"{value:,.{digits}f}"
    if not unit:
        return reading
    return (f'<span class="sr-only">{reading} {unit}</span>'
            f'<span aria-hidden="true">{reading}<small>{unit}</small></span>')


def stage(night, key, name):
    v = night.get(key) if night.get("sleep_h") is not None else None
    minutes = None if v is None else round(v * 60)
    label = f"{name} {minutes} 分钟" if minutes is not None else f"{name} 待同步"
    return f'<span aria-label="{label}">{name} <b>{duration(minutes)}</b></span>'


def ring(label, value, color):
    score = "—" if value is None else f"{value:.0f}"
    return f"""<button class="ring {color}" data-open="scores" aria-label="{label} {score} 分，查看评分趋势">
       <span><svg viewBox="0 0 84 84" aria-hidden="true"><circle cx="42" cy="42" r="37"/>
       <circle cx="42" cy="42" r="37" pathLength="100" stroke-dasharray="{value or 0} 100" opacity="{1 if value else 0}"/></svg>
       <b>{score}</b></span>{label}</button>"""


def clock(v):
    if v is None:
        return "—"
    h, m = divmod(round((v+18)*60) % 1440, 60)
    return f"{h:02d}:{m:02d}"


def components(days, today, hour, *, mobile, name=""):
    yesterday = today - DAY
    night, activity = days.get(str(today), {}), days.get(str(yesterday), {})
    changes = {key: change_from_baseline(days, yesterday if key in ("steps", "activity_score", "active_kcal") else today, key)
               for key in UNITS}
    insight, tip = focus(changes, night)
    greeting = "早安" if hour < 12 else "下午好" if hour < 18 else "晚上好"
    if name and name != "演示":
        greeting += "，" + escape(name)
    sleep_score = night.get("sleep_score")
    score = "待同步" if sleep_score is None else f"{sleep_score:.0f}"
    legend, sleep_bars = bar_chart(days, today, "sleep_h", 7 if mobile else 14)
    tokens = dict(
        style=(ROOT / "report_style.css").read_text(encoding="utf8"),
        date=f"{today.year}年{today.month}月{today.day}日　星期{'一二三四五六日'[today.weekday()]}",
        iso=str(today), yesterday=f"{yesterday.month} 月 {yesterday.day} 日",
        greet=greeting, insight=insight, tip=tip, dog=puppy(hour, night, changes),
        sleep=sleep_number(night.get("sleep_h")), sleep_ref=legend, sleep_bars=sleep_bars,
        score=f'<span aria-label="睡眠分 {score}">睡眠分 <b>{score}</b></span>',
        deep=stage(night, "deep_h", "深睡"), rem=stage(night, "rem_h", "REM"),
    )
    tokens["sleep_note"] = ""
    if night.get("sleep_h") is not None and not insight.startswith("昨夜比平时"):
        tokens["sleep_note"] = f'<p class="sleep-note">{delta(changes["sleep_h"], "sleep_h")}</p>'
    tokens.update({"icon_" + k: icon(k) for k in PICTOGRAMS})

    def comparison(key, value):
        if value is None:
            return "—"
        return delta(changes[key], key)

    recovery = [("readiness", "准备度", "mint", "scores", "sun"),
                ("hrv", "夜间平均 HRV", "mint", "hrv", "pulse"),
                ("rhr", "最低静息心率", "coral", "rhr", "heart")]
    if not mobile:
        recovery.append(("temp_dev", "体温偏差", "sky", "temp", "temp"))
    rows = []
    for key, label, color, route, symbol in recovery:
        v = night.get(key)
        if key == "temp_dev":
            reading = measure(v, "°C", 2)
            change = "Oura 基线" if v is not None else "—"
        else:
            reading = measure(v, UNITS[key])
            change = comparison(key, v)
        start = f'<div class="metric {color}">' if mobile else f'<button class="metric {color}" data-open="{route}">'
        end = "</div>" if mobile else icon("next") + "</button>"
        trend = sparkline(days, today, key, 7 if mobile else 14)
        rows.append(f'{start}<span class="metric-name">{icon(symbol)}{label}</span>'
                    f'{trend}<b>{reading}</b><span class="diff">{change}</span>{end}')
    tokens["metrics"] = "".join(rows)

    def column(source, key, label):
        v = source.get(key)
        a11y = f'{yesterday:%m/%d} 步数' if key == "steps" else label
        return (f'<div class="reading"><span aria-label="{a11y}">{label}</span>'
                f'<b>{measure(v, UNITS[key])}</b><span class="diff">{comparison(key, v)}</span></div>')

    if mobile:
        tokens["activity"] = "".join(column(activity, k, label) for k, label in
                                     [("steps","步数"), ("active_kcal","活动消耗"), ("activity_score","活动分")])
        return tokens
    tokens.update(
        rings=ring("睡眠分", sleep_score, "lilac") + ring("今日准备度", night.get("readiness"), "mint")
              + ring("昨日活动分", activity.get("activity_score"), "gold"),
        light=stage(night, "light_h", "浅睡"),
        bedtime=clock(night.get("bed_clock")), wake=clock(night.get("wake_clock")),
        efficiency=measure(night.get("efficiency"), "%"),
        sleep_change=comparison("sleep_h", night.get("sleep_h")),
        steps=measure(activity.get("steps"), "步"),
        steps_change=comparison("steps", activity.get("steps")),
        kcal=measure(activity.get("active_kcal"), "kcal"),
        movement=measure(activity.get("mvpa_min"), "分钟"),
    )
    tokens["steps_ref"], tokens["steps_bars"] = bar_chart(days, yesterday, "steps", 7)
    return tokens


def fill(template, tokens):
    return re.sub(r"\{\{([a-z_]+)\}\}", lambda m: tokens[m[1]], template)


def mobile_html(days, today, hour, *, demo=False):
    tokens = components(days, today, hour, mobile=True)
    tokens["view"] = "demo" if demo else "daily"
    tokens["title"] = "合成数据演示" if demo else "Oura 日报"
    return fill((ROOT / "daily_template.html").read_text(encoding="utf8"), tokens)
