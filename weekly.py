#!/usr/bin/env python3
"""FH Coach — еженедельная сводка прогресса.

    python3 weekly.py [--days 7]

Собирает все сессии за период: динамика лучших кругов по трассам,
стабильность (разброс), суммарный наезд и главные потери.
Итог — reports/weekly.html.
"""
import argparse
import glob
import os
import time
from collections import defaultdict

from analyzer import (load_log, clean_rewinds, split_laps, complete_laps,
                      is_warmup, is_dirty, is_truncated, analyze_lap,
                      consistency)
from carlib import display_name
from tracklib import TrackDB

HERE = os.path.dirname(os.path.abspath(__file__))


def _session_date(path: str) -> str:
    """YYYY-MM-DD из имени session_YYYYMMDD_HHMMSS.jsonl."""
    b = os.path.basename(path)
    return f"{b[8:12]}-{b[12:14]}-{b[14:16]}"


def collect(days: int = 7) -> dict:
    db = TrackDB()
    cutoff = time.time() - days * 86400
    tracks = defaultdict(list)   # трасса -> [(date, best, spread, car)]
    total_km = 0.0
    total_laps = 0
    for f in sorted(glob.glob(os.path.join(HERE, "sessions", "session_*.jsonl"))):
        if os.path.getmtime(f) < cutoff:
            continue
        try:
            frames = clean_rewinds(load_log(f))
            laps = [l for l in complete_laps(split_laps(frames))
                    if not is_warmup(l)]
            if not laps:
                continue
            track, _ = db.identify_any(laps)
            track = track or "не опознана"
            whole = [l for l in laps if not is_truncated(l)] or laps
            ref = min(whole, key=lambda l: analyze_lap(l, l[0]["lap"]).time_s or 1e9)
            clean = [l for l in whole if not is_dirty(l, ref)["dirty"]] or whole
            analyses = [analyze_lap(l, l[0]["lap"]) for l in clean]
            cons = consistency(analyses)
            car = display_name(frames[-1].get("car") or {})
            km = sum((l[-1]["dist"] - l[0]["dist"]) for l in clean
                     if l[-1]["dist"] > l[0]["dist"]) / 1000.0
            total_km += km
            total_laps += len(clean)
            if cons and cons.get("best"):
                tracks[track].append({
                    "date": _session_date(f), "best": cons["best"],
                    "spread": cons.get("spread"), "car": car,
                    "laps": cons.get("laps"),
                })
        except Exception:
            continue
    return {"tracks": dict(tracks), "total_km": total_km,
            "total_laps": total_laps, "days": days}


def render(days: int = 7, out_path: str | None = None) -> str:
    data = collect(days)
    blocks = []
    for track, rows in sorted(data["tracks"].items()):
        rows.sort(key=lambda r: (r["date"], r["best"]))
        best_ever = min(r["best"] for r in rows)
        first, last = rows[0]["best"], rows[-1]["best"]
        trend = last - first
        arrow = ("📉 быстрее" if trend < -0.05 else
                 ("📈 медленнее" if trend > 0.05 else "➖ стабильно"))
        trs = "".join(
            f"<tr{' style=background:#fff3c4' if r['best'] == best_ever else ''}>"
            f"<td>{r['date']}</td><td>{r['car']}</td>"
            f"<td><b>{r['best']:.3f} с</b></td>"
            f"<td>{r['spread'] if r['spread'] is not None else '—'}</td>"
            f"<td>{r['laps']}</td></tr>" for r in rows)
        blocks.append(
            f"<h2>{track} <span class='meta'>— {arrow} "
            f"({trend:+.3f} с за период), рекорд периода {best_ever:.3f} с</span></h2>"
            f"<table><tr><th>Дата</th><th>Машина</th><th>Лучший</th>"
            f"<th>Разброс</th><th>Кругов</th></tr>{trs}</table>")
    out_path = out_path or os.path.join(HERE, "reports", "weekly.html")
    html = f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<title>FH Coach — сводка за {data['days']} дней</title>
<style>
body{{font-family:Segoe UI,system-ui,sans-serif;max-width:900px;margin:24px auto;
padding:0 16px;color:#1a1a1a;background:#fafafa}}
h2{{font-size:18px;margin-top:28px;border-bottom:2px solid #c22;padding-bottom:4px}}
table{{border-collapse:collapse;width:100%;background:#fff}}
td,th{{border:1px solid #ddd;padding:5px 10px;font-size:14px}}
th{{background:#222;color:#fff;text-align:left}}
.meta{{color:#666;font-size:13px;font-weight:normal}}
</style></head><body>
<h1>📅 Прогресс за {data['days']} дней</h1>
<p>Кругов: <b>{data['total_laps']}</b> · наезд: <b>{data['total_km']:.1f} км</b></p>
{''.join(blocks) or '<p>За период сессий нет — покатай и возвращайся.</p>'}
</body></html>"""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[weekly] сохранено: {out_path}")
    return out_path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=7)
    a = ap.parse_args()
    render(a.days)
