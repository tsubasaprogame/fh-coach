#!/usr/bin/env python3
"""Пакеты-призраки: обмен эталонными кругами между игроками.

Призрак = JSON-файл в папке ghosts/:
  name      — имя автора/призрака,
  car       — класс/PI/привод машины,
  created   — дата,
  lap_time  — время круга,
  track     — отпечаток трассы (fingerprint + signature, как в tracklib),
  ref       — круг как [[dist_м, speed_мс], ...] от начала круга.

Чужой призрак кладётся в ghosts/ — программа сама подберёт его к текущей
трассе по отпечатку и будет сравнивать тебя с ним.
"""
import json
import os
import re
import time

from analyzer import lap_time
from delta import build_reference
from tracklib import fingerprint, signature, path_length, _match_dist, MATCH_THRESHOLD

GHOST_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ghosts")
GHOST_THRESHOLD = 0.06   # мягче, чем у tracklib: отпечаток круга гуляет от заезда к заезду


def _slug(name: str) -> str:
    s = re.sub(r"[^\w\-]+", "_", name.strip(), flags=re.UNICODE)
    return s[:40] or "ghost"


def save_ghost(name: str, car: dict, lap_frames, track_name: str | None = None,
               lap_time_s: float | None = None, conditions: dict | None = None) -> str:
    """Сохраняет круг как призрака, возвращает путь к файлу.
    lap_time_s — официальное время (если круг обрезан до линии с/ф,
    время всё равно храним полное, как в игре)."""
    if path_length(lap_frames) < 300:
        raise ValueError("круг слишком короткий для призрака")
    ref = build_reference(lap_frames)
    # децимация до ~400 точек — для дельты хватает, файл в разы легче
    step = max(ref["lap_dist"] / 400, 1e-6)
    pts, next_d = [], ref["d"][0]
    for d, t, v in zip(ref["d"], ref["t"], ref["v"]):
        if d >= next_d:
            pts.append([round(d, 1), round(t, 3), round(v, 3)])
            next_d = d + step
    if pts[-1][0] < ref["d"][-1]:
        pts.append([round(ref["d"][-1], 1), round(ref["t"][-1], 3), round(ref["v"][-1], 3)])
    ghost = {
        "name": name,
        "track_name": track_name,
        "car": car or {},
        "created": time.strftime("%Y-%m-%d %H:%M"),
        "lap_time": round(lap_time_s if lap_time_s is not None
                          else lap_time(lap_frames), 3),
        "lap_dist": round(ref["lap_dist"], 1),
        "conditions": conditions or {},
        "track": {"fingerprint": fingerprint(lap_frames),
                  "signature": signature(lap_frames)},
        # dist у Forza — не метры (свой масштаб), поэтому время храним явно
        "ref": pts,
    }
    # координаты трассы — для мини-карты оверлея и привязки к позиции
    try:
        import routelib
        tpts = routelib._points(lap_frames)
        if tpts:
            ghost["pts"] = tpts
    except Exception:
        pass
    os.makedirs(GHOST_DIR, exist_ok=True)
    path = os.path.join(GHOST_DIR, _slug(name) + ".json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(ghost, f, ensure_ascii=False, indent=1)
    return path


def load_ghosts(dir_path: str = GHOST_DIR) -> list[dict]:
    out = []
    if not os.path.isdir(dir_path):
        return out
    for fn in sorted(os.listdir(dir_path)):
        if fn.endswith(".json"):
            try:
                with open(os.path.join(dir_path, fn), encoding="utf-8") as f:
                    g = json.load(f)
                if g.get("track", {}).get("fingerprint") and g.get("ref"):
                    g["_file"] = fn
                    out.append(g)
            except (json.JSONDecodeError, OSError):
                continue
    return out


def match_ghost(lap_frames, ghosts: list[dict] | None = None,
                car_ordinal: int | None = None, car_pi: int | None = None,
                same_car_only: bool = False) -> tuple[dict | None, float]:
    """Призрак для трассы данного круга: среди совпавших по отпечатку
    сначала ищем самый быстрый НА ТОЙ ЖЕ МАШИНЕ И ТОМ ЖЕ PI (тюнинг меняет
    PI — spec/сток и тюн не смешиваем), иначе — абсолютный быстрейший.
    same_car_only=True — только та же машина (без фолбэка)."""
    ghosts = load_ghosts() if ghosts is None else ghosts
    fp, sig = fingerprint(lap_frames), signature(lap_frames)
    if not fp:
        return None, 1e9
    cands = []
    for g in ghosts:
        d = _match_dist(fp, sig, g["track"])
        if d < GHOST_THRESHOLD:
            cands.append((g, d))
    if not cands:
        return None, 1e9

    def _fastest(items):
        return min(items, key=lambda gd: gd[0].get("lap_time") or 1e9)

    if car_ordinal is not None:
        same = [(g, d) for g, d in cands
                if (g.get("car") or {}).get("ordinal") == car_ordinal
                and (car_pi is None or (g.get("car") or {}).get("pi") in (None, car_pi))]
        if same:
            return _fastest(same)
        if same_car_only:
            return None, 1e9
    return _fastest(cands)


def ghost_reference(ghost: dict) -> dict:
    """Призрак -> референс формата delta.build_reference.
    Формат ref v2: [dist, time, speed]; старый v1 [dist, speed] — время
    восстанавливаем интегрированием и масштабируем к lap_time."""
    ref = ghost["ref"]
    d = [p[0] for p in ref]
    if len(ref[0]) >= 3:                      # v2: время сохранено
        t = [p[1] for p in ref]
        v = [p[2] for p in ref]
    else:                                     # v1: восстановление
        v = [p[1] for p in ref]
        t = [0.0]
        for i in range(1, len(d)):
            dv = max(0.5, (v[i] + v[i - 1]) / 2)
            t.append(t[-1] + (d[i] - d[i - 1]) / dv)
        lt = ghost.get("lap_time")
        if lt and t[-1] > 0:                  # dist-единицы игры ≠ метры
            k = lt / t[-1]
            t = [x * k for x in t]
    return {"d": d, "t": t, "v": v, "lap_dist": d[-1], "lap_time": t[-1],
            "pts": ghost.get("pts")}
