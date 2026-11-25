#!/usr/bin/env python3
"""Конкретные подсказки из сравнения с эталоном — работают на любой трассе.

Не шаблоны «улучши апекс», а измеренные точки:
  - точки торможения: где эталон тормозит позже/раньше (по падению скорости);
  - точка открытия газа: где эталон уже разгоняется, а ты ещё нет;
  - минимумы скорости в поворотах.
Каждая подсказка привязана к сектору и оценена в секундах потери.
"""
from delta import build_reference, brake_markers, time_at, speed_at

KMH = 3.6


def _accel_markers(ref: dict, thr: float = 0.6) -> list[float]:
    """Дистанции, где скорость начинает расти после минимума (открытие газа)."""
    d, v = ref["d"], ref["v"]
    out = []
    n = len(v)
    for i in range(1, n - 1):
        if v[i] >= v[i - 1] or v[i] <= v[i + 1]:
            continue  # не локальный минимум
        # ищем, где после минимума скорость выросла на 2 м/с
        base = v[i]
        for j in range(i + 1, min(n, i + 200)):
            if v[j] > base + 2.0:
                if not out or d[j] - out[-1] > 80:
                    out.append(d[j])
                break
    return out


def _pair_markers(ref_ms: list[float], cur_ms: list[float],
                  max_gap: float = 250.0) -> list[tuple[float, float]]:
    """Пары ближайших маркеров (эталон, ты): (дистанция, ты − эталон)."""
    pairs = []
    used = set()
    for rm in ref_ms:
        best, best_g = None, max_gap
        for k, cm in enumerate(cur_ms):
            g = cm - rm
            if abs(g) < best_g and k not in used:
                best, best_g = k, g
        if best is not None:
            used.add(best)
            pairs.append((rm, best_g))
    return pairs


def _sector_of(d: float, lap_dist: float, n: int = 10) -> int:
    return min(n, max(1, int(d / (lap_dist / n)) + 1))


def _gps_length(lap_frames: list[dict]) -> float:
    pts = [(f["pos"][0], f["pos"][2]) for f in lap_frames if f.get("pos")]
    import math
    return sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
               for i in range(len(pts) - 1)) if len(pts) > 1 else 0.0


def reference_tips(lap_frames: list[dict], ref: dict,
                   sectors: list[dict] | None = None,
                   max_tips: int = 5) -> list[str]:
    """Список конкретных подсказок: круг против эталона ref."""
    cur = build_reference(lap_frames)
    lap_dist = min(ref["lap_dist"], cur["lap_dist"])
    # dist у Forza — не метры: переводим дистанции через длину GPS-следа
    gps_m = _gps_length(lap_frames)
    to_m = gps_m / cur["lap_dist"] if cur["lap_dist"] > 0 else 1.0
    # потери по секторам — чтобы оценить важность каждой точки
    lost_by_sector = {}
    for s in (sectors or []):
        lost_by_sector[s["i"]] = s["lost"]

    cands = []  # (важность_сектора, текст)

    # 1. Точки торможения
    for rm, gap in _pair_markers(brake_markers(ref), brake_markers(cur)):
        gap_m = gap * to_m
        if abs(gap_m) < 8:    # меньше 8 м — в пределах нормы
            continue
        s = _sector_of(rm, lap_dist)
        if gap < 0:
            txt = (f"S{s}: ты тормозишь на {abs(gap_m):.0f} м РАНЬШЕ эталона — "
                   f"перенеси точку позже (ориентир: следующий репер после привычного)")
        else:
            txt = (f"S{s}: тормозишь на {gap_m:.0f} м позже эталона — "
                   f"риск вылета; лучше чуть раньше и неси скорость")
        cands.append((lost_by_sector.get(s, 0), abs(gap_m), txt))

    # 2. Открытие газа
    for rm, gap in _pair_markers(_accel_markers(ref), _accel_markers(cur)):
        gap_m = gap * to_m
        if gap_m < 12:        # газ позже эталона на 12+ м
            continue
        s = _sector_of(rm, lap_dist)
        txt = (f"S{s}: газ на {gap_m:.0f} м позже эталона — "
               f"начинай открываться раньше, даже ценой линии")
        cands.append((lost_by_sector.get(s, 0), gap_m, txt))

    # 3. Минимумы скорости (из таблицы секторов)
    for s in (sectors or []):
        # v_min < 40 км/ч — это старт с места или полная остановка, не совет
        if s["v_min"] < 40 or s["lost"] > 5.0:
            continue
        dv = s["v_min_ref"] - s["v_min"]
        if dv > 8 and s["lost"] > 0.08:
            txt = (f"S{s['i']}: минимум {s['v_min']:.0f} км/ч против "
                   f"{s['v_min_ref']:.0f} у эталона (−{s['lost']:.2f} с) — "
                   f"не перетармаживай, неси скорость через апекс")
            cands.append((s["lost"], dv, txt))

    # сортировка: сначала сектора с реальной потерей, затем по величине эффекта
    cands.sort(key=lambda c: (-c[0], -c[1]))
    # по одному совету каждого типа на сектор
    out, seen = [], set()
    for _, _, txt in cands:
        sector = txt.split(":")[0]
        kind = "тормоз" if "тормоз" in txt else ("газ" if "газ" in txt else "минимум")
        if (sector, kind) in seen:
            continue
        seen.add((sector, kind))
        out.append(txt)
        if len(out) >= max_tips:
            break
    return out
