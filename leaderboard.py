#!/usr/bin/env python3
"""Лидерборд: все машины x все трассы.

Собирает лучшие времена из двух источников:
- ghosts/*.json  — призраки (свои рекорды и чужие, с условиями заезда);
- sessions/*.jsonl — логи сессий (лучший чистый ПОЛНЫЙ круг; трасса
  определяется через tracklib).

Итог — reports/leaderboard.html: по каждой трассе таблица, отсортированная
по времени; жирным — лучший круг на каждой машине, золотым — абсолютный.
"""
import glob
import json
import os

from analyzer import (load_log, clean_rewinds, split_laps, complete_laps,
                      is_warmup, analyze_lap, is_dirty, is_truncated, conditions)
from carlib import display_name, CLASSES
from speclib import spec_tag
from tracklib import TrackDB

HERE = os.path.dirname(os.path.abspath(__file__))


def _from_ghosts() -> list[dict]:
    rows = []
    for f in glob.glob(os.path.join(HERE, "ghosts", "*.json")):
        try:
            g = json.load(open(f, encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not g.get("track_name") or not g.get("lap_time"):
            continue
        car = g.get("car") or {}
        rows.append({
            "track": g["track_name"],
            "car": display_name(car) if car.get("ordinal") is not None else "?",
            "car_ordinal": car.get("ordinal"),
            "class": CLASSES.get(car.get("class"), "?"),
            "pi": car.get("pi"),
            "spec": spec_tag(car),
            "driver": g.get("name", "?"),
            "lap_time": g["lap_time"],
            "cond": (g.get("conditions") or {}).get("tag", ""),
            "date": g.get("created", ""),
            "source": "призрак",
            "potential": None,
        })
    return rows


def _from_sessions(db: TrackDB) -> list[dict]:
    rows = []
    for f in sorted(glob.glob(os.path.join(HERE, "sessions", "session_*.jsonl"))):
        try:
            frames = clean_rewinds(load_log(f))
            laps = [l for l in complete_laps(split_laps(frames)) if not is_warmup(l)]
            if not laps:
                continue
            track, conf = db.identify_any(laps)
            if not track:
                continue
            whole = [l for l in laps if not is_truncated(l)] or laps
            ref = min(whole, key=lambda l: analyze_lap(l, l[0]["lap"]).time_s or 1e9)
            clean = [l for l in whole if not is_dirty(l, ref)["dirty"]] or whole
            best = min(clean, key=lambda l: analyze_lap(l, l[0]["lap"]).time_s or 1e9)
            a = analyze_lap(best, best[0]["lap"])
            # потенциал: сборка лучших микросекторов всех чистых кругов сессии
            pot_t = None
            try:
                from delta import potential_time
                pot = potential_time(clean)
                pot_t = pot["time"] if pot else None
            except Exception:
                pass
            car = frames[-1].get("car") or {}
            rows.append({
                "track": track,
                "car": display_name(car),
                "car_ordinal": car.get("ordinal"),
                "class": CLASSES.get(car.get("class"), "?"),
                "pi": car.get("pi"),
                "spec": spec_tag(car),
                "driver": "я",
                "lap_time": round(a.time_s, 3),
                "cond": conditions([x for l in laps for x in l])["tag"],
                "date": "%s.%s %s:%s" % (os.path.basename(f)[14:16],
                                          os.path.basename(f)[12:14],
                                          os.path.basename(f)[17:19],
                                          os.path.basename(f)[19:21]),
                "source": "сессия",
                "potential": pot_t,
            })
        except Exception:
            continue
    return rows


def collect() -> dict[str, list[dict]]:
    rows = _from_ghosts() + _from_sessions(TrackDB())
    tracks: dict[str, list[dict]] = {}
    for r in rows:
        tracks.setdefault(r["track"], []).append(r)
    for v in tracks.values():
        v.sort(key=lambda r: r["lap_time"])
    return dict(sorted(tracks.items()))


def _sprint_block() -> str:
    """Таблица спринтов A→B из routes.json: лучшее время, машина, проезды."""
    try:
        import routelib
        routes = routelib.load()
    except Exception:
        return ""
    rows = [r for r in routes.values() if r.get("best_time")]
    if not rows:
        return ""
    rows.sort(key=lambda r: r.get("name", ""))
    trs = []
    for r in rows:
        car = r.get("car") or {}
        name = display_name(car) if car.get("ordinal") is not None else "?"
        cls = CLASSES.get(car.get("class"), "?")
        km = (r.get("distance_m") or 0) / 1000.0
        avg = (r["distance_m"] / r["best_time"] * 3.6) if km else 0
        trs.append(f"<tr><td>{r.get('name', '?')}</td>"
                   f"<td><b>{r['best_time']:.3f} с</b></td>"
                   f"<td>{km:.1f} км</td><td>{avg:.0f} км/ч</td>"
                   f"<td>{name}</td><td>{cls}</td><td>{r.get('pi') or car.get('pi') or '—'}</td>"
                   f"<td>{r.get('runs', 1)}</td></tr>")
    return ("<h2>🏁 Спринты A→B <span class='meta'>— лучший проезд "
            "каждого маршрута</span></h2>"
            "<table><tr><th>Маршрут</th><th>Лучшее время</th><th>Длина</th>"
            "<th>Средняя V</th><th>Машина</th><th>Класс</th><th>PI</th>"
            "<th>Проездов</th></tr>" + "".join(trs) + "</table>")


def render(out_path: str | None = None) -> str:
    tracks = collect()
    out_path = out_path or os.path.join(HERE, "reports", "leaderboard.html")
    classes = sorted({r["class"] for v in tracks.values() for r in v} - {"?"})
    blocks = []
    for track, rows in tracks.items():
        best_abs = rows[0]["lap_time"]
        best_per_car: dict = {}
        for r in rows:
            k = (r["car_ordinal"], r["pi"])   # spec и тюнинг — разные машины
            if k not in best_per_car or r["lap_time"] < best_per_car[k]:
                best_per_car[k] = r["lap_time"]
        trs = []
        for r in rows:
            style = ""
            if r["lap_time"] == best_abs:
                style = " style='background:#fff3c4;font-weight:bold'"
            elif best_per_car.get((r["car_ordinal"], r["pi"])) == r["lap_time"]:
                style = " style='font-weight:bold'"
            gap = r["lap_time"] - best_abs
            spec_html = (" <b style='color:#0a7'>SPEC</b>" if r["spec"] == "SPEC"
                         else (f" <span class='meta'>{r['spec']}</span>" if r["spec"] else ""))
            trs.append(
                f"<tr data-class='{r['class']}'{style}><td>{r['lap_time']:.3f} с</td>"
                f"<td>{'+' if gap > 0 else ''}{gap:.3f}</td>"
                f"<td>{r['class']}</td>"
                f"<td>{r['car']}{spec_html}</td><td>{r['pi'] or '—'}</td>"
                f"<td>{r['driver']}</td>"
                f"<td>{r['cond']}</td><td>{r['date']}</td>"
                f"<td>{r['source']}</td></tr>")
        pot_rows = [r for r in rows if r.get("potential")]
        pot_html = ""
        if pot_rows:
            bp = min(pot_rows, key=lambda r: r["potential"])
            pot_html = (f"<p class='meta'>💎 Потенциальное время: "
                        f"<b>{bp['potential']:.3f} с</b> ({bp['car']}) — сборка "
                        f"лучших секторов из всех чистых кругов.</p>")
        blocks.append(
            f"<h2>{track} <span class='meta'>— рекорд: {best_abs:.3f} с</span></h2>"
            f"{pot_html}"
            f"<table><tr><th>Время</th><th>Отст.</th><th>Класс</th><th>Машина</th>"
            f"<th>PI</th><th>Пилот</th>"
            f"<th>Условия</th><th>Дата</th><th>Источник</th></tr>{''.join(trs)}</table>")
    btns = "<button data-cls='' class='flt active'>Все</button>" + "".join(
        f"<button data-cls='{c}' class='flt'>{c}</button>" for c in classes)
    html = f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<title>FH Coach — лидерборд</title>
<style>
body{{font-family:Segoe UI,system-ui,sans-serif;max-width:1000px;margin:24px auto;padding:0 16px;color:#1a1a1a;background:#fafafa}}
h1{{font-size:24px}} h2{{font-size:18px;margin-top:32px;border-bottom:2px solid #c22;padding-bottom:4px}}
table{{border-collapse:collapse;width:100%;background:#fff}}
td,th{{border:1px solid #ddd;padding:6px 10px;font-size:14px}}
th{{background:#222;color:#fff;text-align:left}}
.meta{{color:#666;font-size:13px;font-weight:normal}}
.flt{{margin:2px;padding:4px 12px;border:1px solid #999;border-radius:14px;background:#fff;cursor:pointer;font-size:13px}}
.flt.active{{background:#222;color:#fff;border-color:#222}}
tr.hidden{{display:none}}
</style></head><body>
<h1>🏆 FH Coach — лидерборд</h1>
<p class="meta">Золотым — абсолютный рекорд трассы, жирным — лучший круг на машине.
Учитываются только чистые полные круги. При фильтре по классу золотая подсветка —
лучший в классе.</p>
<p id='filters'>Класс: {btns}</p>
{''.join(blocks) or '<p>Пока нет данных — проедь пару сессий.</p>'}
{_sprint_block()}
<script>
document.getElementById('filters').addEventListener('click', e => {{
  const b = e.target.closest('button.flt'); if (!b) return;
  document.querySelectorAll('.flt').forEach(x => x.classList.remove('active'));
  b.classList.add('active');
  const cls = b.dataset.cls;
  document.querySelectorAll('tr[data-class]').forEach(tr => {{
    tr.classList.toggle('hidden', cls && tr.dataset.class !== cls);
  }});
  // золотая подсветка — лучшая ВИДИМАЯ строка каждой таблицы
  document.querySelectorAll('table').forEach(tb => {{
    let best = null;
    tb.querySelectorAll('tr[data-class]').forEach(tr => {{
      if (tr.classList.contains('hidden')) return;
      const t = parseFloat(tr.cells[0].textContent);
      if (best === null || t < best) best = t;
    }});
    tb.querySelectorAll('tr[data-class]').forEach(tr => {{
      if (tr.classList.contains('hidden')) return;
      const t = parseFloat(tr.cells[0].textContent);
      if (t === best) {{ tr.style.background = '#fff3c4'; tr.style.fontWeight = 'bold'; }}
      else if (tr.style.background === 'rgb(255, 243, 196)') {{ tr.style.background = ''; }}
    }});
  }});
}});
</script>
</body></html>"""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    # компактные рекорды для оверлея: трасса -> класс -> лучшее время
    records: dict[str, dict[str, float]] = {}
    for track, rows in tracks.items():
        for r in rows:
            if r["class"] == "?":
                continue
            cur = records.setdefault(track, {}).get(r["class"])
            if cur is None or r["lap_time"] < cur:
                records[track][r["class"]] = r["lap_time"]
    with open(os.path.join(HERE, "records.json"), "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=1)
    print(f"[leaderboard] сохранён: {out_path}")
    return out_path


if __name__ == "__main__":
    render()
