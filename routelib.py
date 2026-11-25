#!/usr/bin/env python3
"""База спринт-маршрутов A→B (идея RouteTracker из dikeckaan/fh6-telemetry-dashboard).

У спринта нет номеров кругов, поэтому маршрут опознаётся по стартовой позиции
(ключ = координаты с округлением до 25 м). После первого проезда маршрут
«выучен»: известна его длина, финиш = 97% длины, лучшее время = эталон.

Файл routes.json:
  key -> {name, distance_m, best_time, runs, car, ref [[dist,time,speed], ...]}
ref — в формате delta.build_reference (игровые единицы dist), чтобы работали
micro_sectors / delta_curve без изменений.
"""
import json
import math
import os
import time

from analyzer import lap_time
from delta import build_reference

ROUTES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "routes.json")
FINISH_RATIO = 0.97
MIN_SPRINT_M = 1200.0      # короче — это не спринт, а дрифт-зона/покатушки
MIN_DISPLACEMENT = 0.5     # доля чистого смещения от пути: A→B, а не круг
MIN_LOOP_M = 2000.0        # длинный заезд — маршрут даже без A→B-формы
                           # (извилистые дороги, петли без счётчика кругов)


def route_key(pos) -> str:
    """Ключ маршрута по стартовой позиции (сетка 25 м)."""
    return f"{round(pos[0] / 25)}:{round(pos[2] / 25)}"


def load(path: str = ROUTES_PATH) -> dict:
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def save(db: dict, path: str = ROUTES_PATH):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=1)


def path_length(frames: list[dict]) -> float:
    """Длина пути по GPS-координатам (метры)."""
    pts = [(f["pos"][0], f["pos"][2]) for f in frames if f.get("pos")]
    return sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
               for i in range(len(pts) - 1)) if len(pts) > 1 else 0.0


def displacement(frames: list[dict]) -> float:
    """Чистое смещение старт→финиш (метры)."""
    pts = [(f["pos"][0], f["pos"][2]) for f in frames if f.get("pos")]
    if len(pts) < 2:
        return 0.0
    return math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1])


def is_sprint(frames: list[dict]) -> bool:
    """Маршрут без счётчика кругов: спринт A→B, извилистая дорога или
    петля. Кольцо с живым счётчиком кругов (lap ≥ 1) маршрутом не считаем."""
    pl = path_length(frames)
    if pl < MIN_SPRINT_M:
        return False
    if max((f.get("lap") or 0) for f in frames) >= 1:
        return False                       # кольцевая гонка — не маршрут
    moving = sum(1 for f in frames if f["speed_ms"] > 10) / max(1, len(frames))
    if moving <= 0.4:
        return False
    disp_ratio = displacement(frames) / pl
    return disp_ratio >= MIN_DISPLACEMENT or pl >= MIN_LOOP_M


def _decimate(ref: dict, points: int = 400) -> list[list[float]]:
    """Сэмплы референса с шагом ~dist/400 — хватает для дельты, файл лёгкий."""
    d, t, v = ref["d"], ref["t"], ref["v"]
    step = max(d[-1] / points, 1e-6)
    out, next_d = [], d[0]
    for i in range(len(d)):
        if d[i] >= next_d:
            out.append([round(d[i], 1), round(t[i], 3), round(v[i], 3)])
            next_d = d[i] + step
    if out[-1][0] < d[-1]:
        out.append([round(d[-1], 1), round(t[-1], 3), round(v[-1], 3)])
    return out


def route_reference(route: dict) -> dict:
    """Запись маршрута -> референс формата delta.build_reference."""
    ref = route["ref"]
    d = [p[0] for p in ref]
    t = [p[1] for p in ref]
    v = [p[2] for p in ref]
    out = {"d": d, "t": t, "v": v, "lap_dist": d[-1], "lap_time": t[-1]}
    if route.get("pts"):
        out["pts"] = route["pts"]
    return out


def _points(frames: list[dict], step_m: float = 25.0) -> list[list[float]]:
    """Точки маршрута [[d, x, z], ...] каждые ~25 м — для привязки позиции
    в оверлее (ревайнд возвращает машину назад, накопленный путь врёт,
    а координата — нет)."""
    import math
    d_raw = [f["dist"] for f in frames]
    frozen = max(d_raw) - min(d_raw) < 10.0
    pts, acc, next_d = [], 0.0, 0.0
    for i, f in enumerate(frames):
        if i:
            if frozen:
                a, b = frames[i - 1]["pos"], f["pos"]
                st = math.hypot(b[0] - a[0], b[2] - a[2])
                acc += st if st < 100 else 0.0
            else:
                acc = f["dist"] - d_raw[0]
        if acc >= next_d and f.get("pos"):
            pts.append([round(acc, 1), round(f["pos"][0], 1),
                        round(f["pos"][2], 1)])
            next_d = acc + step_m
    return pts


def record_run(key: str, frames: list[dict], car: dict | None = None,
               name: str | None = None, path: str = ROUTES_PATH) -> tuple[dict, bool]:
    """Записывает проезд по маршруту. Возвращает (запись, is_new_record)."""
    db = load(path)
    ref = build_reference(frames)
    if frames[0].get("race_time") is not None and \
            frames[-1].get("race_time") is not None:
        t = frames[-1]["race_time"] - frames[0]["race_time"]
    else:
        t = lap_time(frames)
    rec = db.get(key) or {"name": name or f"Спринт {key}", "runs": 0,
                          "best_time": None, "distance_m": 0.0, "ref": None,
                          "car": car or {}, "created": time.strftime("%Y-%m-%d %H:%M")}
    rec["runs"] = rec.get("runs", 0) + 1
    rec["distance_m"] = max(rec.get("distance_m", 0.0), round(path_length(frames), 1))
    if name:
        rec["name"] = name
    is_record = rec["best_time"] is None or t < rec["best_time"]
    if is_record:
        rec["best_time"] = round(t, 3)
        rec["ref"] = _decimate(ref)
        rec["car"] = car or rec.get("car") or {}
    pts = _points(frames)
    if pts and (len(pts) >= len(rec.get("pts") or [])):
        rec["pts"] = pts
    db[key] = rec
    save(db, path)
    return rec, is_record


def match(key: str, path: str = ROUTES_PATH) -> dict | None:
    """Маршрут по ключу; соседние клетки сетки тоже считаем тем же маршрутом
    (стартовая решётка гуляет на десятки метров)."""
    db = load(path)
    if key in db:
        return db[key]
    try:
        x, z = (int(v) for v in key.split(":"))
    except ValueError:
        return None
    for dx in (-1, 0, 1):
        for dz in (-1, 0, 1):
            r = db.get(f"{x + dx}:{z + dz}")
            if r:
                return r
    return None
