#!/usr/bin/env python3
"""FH Coach — сравнение двух заездов (сессий).

    python3 compare.py sessions/A.jsonl sessions/B.jsonl [-o out.html]

Наложенные графики скорости по дистанции, дельта-кривая B относительно A
и таблица посекторных разниц (10 микросекторов). Лучший чистый круг
каждой сессии берётся автоматически.
"""
import argparse
import base64
import io
import os

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from analyzer import (load_log, clean_rewinds, split_laps, complete_laps,
                      is_warmup, is_dirty, is_truncated, analyze_lap, KMH)
from carlib import display_name
from delta import build_reference, time_at, speed_at, sector_durations

HERE = os.path.dirname(os.path.abspath(__file__))


def _b64(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110, bbox_inches="tight")
    plt.close(fig)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def best_clean_lap(path: str):
    """Лучший чистый полный круг сессии + метаданные."""
    frames = clean_rewinds(load_log(path))
    laps = [l for l in complete_laps(split_laps(frames)) if not is_warmup(l)]
    if not laps:
        return None
    whole = [l for l in laps if not is_truncated(l)] or laps
    ref_lap = min(whole, key=lambda l: analyze_lap(l, l[0]["lap"]).time_s or 1e9)
    clean = [l for l in whole if not is_dirty(l, ref_lap)["dirty"]] or whole
    best = min(clean, key=lambda l: analyze_lap(l, l[0]["lap"]).time_s or 1e9)
    a = analyze_lap(best, best[0]["lap"])
    car = frames[-1].get("car") or {}
    return {"lap": best, "time": a.time_s, "car": display_name(car),
            "ref": build_reference(best),
            "file": os.path.basename(path)}


def render(path_a: str, path_b: str, out_path: str | None = None) -> str:
    A, B = best_clean_lap(path_a), best_clean_lap(path_b)
    if not A or not B:
        raise SystemExit("в одной из сессий нет полных кругов")
    ra, rb = A["ref"], B["ref"]
    lap_dist = min(ra["lap_dist"], rb["lap_dist"])

    # график скоростей
    fig, ax = plt.subplots(figsize=(10, 4))
    xs = [lap_dist * i / 200 for i in range(201)]
    ax.plot(xs, [speed_at(ra, x) * KMH for x in xs], lw=1.6,
            label=f"A: {A['car']} {A['time']:.3f} с")
    ax.plot(xs, [speed_at(rb, x) * KMH for x in xs], lw=1.6,
            label=f"B: {B['car']} {B['time']:.3f} с")
    ax.set_xlabel("Дистанция, м"); ax.set_ylabel("Скорость, км/ч")
    ax.legend(); ax.grid(alpha=0.3); ax.set_title("Скорость: A против B")
    img_speed = _b64(fig)

    # дельта-кривая: сколько B проигрывает/выигрывает A к каждой точке
    fig, ax = plt.subplots(figsize=(10, 3))
    ds = [time_at(rb, x) - time_at(ra, x) for x in xs]
    ax.plot(xs, ds, lw=1.6, color="#c22")
    ax.axhline(0, color="#888", lw=0.8)
    ax.fill_between(xs, ds, 0, where=[d > 0 for d in ds], color="#c22", alpha=0.15)
    ax.fill_between(xs, ds, 0, where=[d <= 0 for d in ds], color="#2e7d32", alpha=0.15)
    ax.set_xlabel("Дистанция, м"); ax.set_ylabel("Δ, с")
    ax.set_title("Дельта B к A (выше 0 — B медленнее)")
    ax.grid(alpha=0.3)
    img_delta = _b64(fig)

    # посекторная таблица (10 равных микросекторов)
    sa = sector_durations(A["lap"])
    sb = sector_durations(B["lap"])
    rows = []
    cum = 0.0
    for i, (ta, tb) in enumerate(zip(sa, sb)):
        d = tb - ta
        cum += d
        c = "#2e7d32" if d < 0 else ("#c22" if d > 0.02 else "#8a8a2e")
        rows.append(f"<tr><td>{i + 1}</td><td>{ta:.3f}</td><td>{tb:.3f}</td>"
                    f"<td style='color:{c};font-weight:bold'>"
                    f"{'+' if d >= 0 else '−'}{abs(d):.3f}</td>"
                    f"<td>{'+' if cum >= 0 else '−'}{abs(cum):.3f}</td></tr>")
    rows = "".join(rows)

    total = B["time"] - A["time"]
    verdict = ("B быстрее" if total < 0 else "B медленнее") + \
              f" на {abs(total):.3f} с"
    out_path = out_path or os.path.join(
        HERE, "reports", f"compare_{A['file'][:-6]}_vs_{B['file'][:-6]}.html")
    html = f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<title>FH Coach — сравнение заездов</title>
<style>
body{{font-family:Segoe UI,system-ui,sans-serif;max-width:1000px;margin:24px auto;
padding:0 16px;color:#1a1a1a;background:#fafafa}}
table{{border-collapse:collapse;background:#fff}}
td,th{{border:1px solid #ddd;padding:5px 10px;font-size:14px}}
th{{background:#222;color:#fff}}
img{{max-width:100%;border:1px solid #eee;border-radius:8px;margin:8px 0}}
.meta{{color:#666;font-size:13px}}
</style></head><body>
<h1>⚔ Сравнение заездов</h1>
<p><b>A:</b> {A['car']} — <b>{A['time']:.3f} с</b> <span class="meta">({A['file']})</span><br>
<b>B:</b> {B['car']} — <b>{B['time']:.3f} с</b> <span class="meta">({B['file']})</span></p>
<p>Итог: <b>{verdict}</b></p>
<h2>Скорость</h2><img src="{img_speed}">
<h2>Дельта по дистанции</h2><img src="{img_delta}">
<h2>Сектора (10 равных участков)</h2>
<table><tr><th>Сектор</th><th>A, с</th><th>B, с</th><th>Δ</th><th>Накопл.</th></tr>
{rows}</table>
</body></html>"""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[compare] сохранено: {out_path}")
    return out_path


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("session_a")
    ap.add_argument("session_b")
    ap.add_argument("-o", "--out", default=None)
    a = ap.parse_args()
    render(a.session_a, a.session_b, a.out)
