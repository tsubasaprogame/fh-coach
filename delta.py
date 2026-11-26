#!/usr/bin/env python3
"""Дельта-движок: сравнение круга с референсом по дистанции.

Трасса режется на микросектора равной длины (по дистанции, не по времени —
так сектора совпадают между кругами). На каждой метке считается delta-time:
сколько секунд круг проигрывает/выигрывает референсу к этой точке.

Референс = лучший свой круг или призрак (чужой круг из ghostlib).
"""
import bisect
import math

KMH = 3.6


def build_reference(lap_frames: list[dict]) -> dict:
    """Референс-круг: дистанция/время/скорость от начала круга."""
    d0 = lap_frames[0]["dist"]
    t0 = lap_frames[0]["ts_ms"]
    d_raw = [f["dist"] for f in lap_frames]
    if max(d_raw) - min(d_raw) < 10.0 and lap_frames[0].get("pos"):
        # в части режимов FH6 счётчик дистанции заморожен — считаем по GPS
        d = [0.0]
        for i in range(1, len(lap_frames)):
            a, b = lap_frames[i - 1]["pos"], lap_frames[i]["pos"]
            step = math.hypot(b[0] - a[0], b[2] - a[2])
            d.append(d[-1] + (step if step < 100 else 0.0))  # телепорты не считаем
    else:
        d = [x - d0 for x in d_raw]
    if all(f.get("race_time") is not None for f in lap_frames):
        # гоночные часы: пауза игры не раздувает эталон
        rt0 = lap_frames[0]["race_time"]
        t = [f["race_time"] - rt0 for f in lap_frames]
    else:
        t = [(f["ts_ms"] - t0) / 1000.0 for f in lap_frames]
    v = [f["speed_ms"] for f in lap_frames]
    # на случай не-монотонности дистанции (рестарты) — чистим
    dd, tt, vv = [d[0]], [t[0]], [v[0]]
    for i in range(1, len(d)):
        if d[i] > dd[-1] + 0.01:
            dd.append(d[i]); tt.append(t[i]); vv.append(v[i])
    return {"d": dd, "t": tt, "v": vv,
            "lap_dist": dd[-1], "lap_time": tt[-1]}


def _interp(xs, ys, x):
    """Линейная интерполяция ys(x) по монотонным xs."""
    i = bisect.bisect_left(xs, x)
    if i <= 0:
        return ys[0]
    if i >= len(xs):
        return ys[-1]
    x0, x1 = xs[i - 1], xs[i]
    if x1 <= x0:
        return ys[i]
    k = (x - x0) / (x1 - x0)
    return ys[i - 1] + k * (ys[i] - ys[i - 1])


def time_at(ref: dict, d: float) -> float:
    return _interp(ref["d"], ref["t"], d)


def speed_at(ref: dict, d: float) -> float:
    return _interp(ref["d"], ref["v"], d)


def delta_curve(ref: dict, lap_frames: list[dict], n: int = 60) -> list[tuple[float, float]]:
    """n меток по дистанции: (дистанция_м, дельта_с). Минус — круг быстрее референса."""
    cur = build_reference(lap_frames)
    lap_dist = min(cur["lap_dist"], ref["lap_dist"])
    out = []
    for i in range(1, n + 1):
        d = lap_dist * i / n
        out.append((d, time_at(cur, d) - time_at(ref, d)))
    return out


def micro_sectors(ref: dict, lap_frames: list[dict], n: int = 10) -> list[dict]:
    """Микросектора равной длины. Для каждого:
    d_start/d_end, delta (накопленная к концу), lost (потеря ВНУТРИ сектора),
    v_min (мин. скорость круга), v_min_ref (мин. скорость референса на том же участке).
    """
    cur = build_reference(lap_frames)
    lap_dist = min(cur["lap_dist"], ref["lap_dist"])
    step = lap_dist / n
    out, prev_delta = [], 0.0
    for i in range(n):
        d0, d1 = step * i, step * (i + 1)
        delta = time_at(cur, d1) - time_at(ref, d1)
        v_min = min(speed_at(cur, d0 + step * k / 10) for k in range(11)) * KMH
        v_min_r = min(speed_at(ref, d0 + step * k / 10) for k in range(11)) * KMH
        out.append({
            "i": i + 1, "d_start": round(d0), "d_end": round(d1),
            "delta": round(delta, 3),
            "lost": round(delta - prev_delta, 3),
            "v_min": round(v_min, 1), "v_min_ref": round(v_min_r, 1),
        })
        prev_delta = delta
    return out


def top_losses(sectors: list[dict], k: int = 3) -> list[dict]:
    """Худшие сектора по потере внутри — куда смотреть в первую очередь."""
    bad = sorted(sectors, key=lambda s: -s["lost"])
    return [s for s in bad if s["lost"] > 0.02][:k]


def sector_durations(lap_frames: list[dict], n: int = 10) -> list[float]:
    """Времена n микросекторов круга (равные доли дистанции этого круга)."""
    ref = build_reference(lap_frames)
    if ref["lap_dist"] <= 0:
        return []
    step = ref["lap_dist"] / n
    out, prev_t = [], 0.0
    for i in range(n):
        t1 = time_at(ref, step * (i + 1))
        out.append(round(t1 - prev_t, 3))
        prev_t = t1
    return out


def potential_time(laps_frames: list[list[dict]], n: int = 10) -> dict | None:
    """Потенциальное время: сумма ЛУЧШИХ времён каждого микросектора
    среди всех переданных кругов (как если бы весь круг ехал так же хорошо,
    как лучший заход на каждом участке).

    Возвращает {"time": сумма, "sectors": [лучшее время сектора...],
    "best_laps": [индекс круга, давшего лучший сектор]}, или None.
    """
    per_lap = [sector_durations(l, n) for l in laps_frames]
    per_lap = [s for s in per_lap if len(s) == n]
    if not per_lap:
        return None
    best_sectors, best_laps = [], []
    for i in range(n):
        bi = min(range(len(per_lap)), key=lambda j: per_lap[j][i])
        best_sectors.append(per_lap[bi][i])
        best_laps.append(bi)
    return {"time": round(sum(best_sectors), 3),
            "sectors": best_sectors, "best_laps": best_laps}


def brake_markers(ref: dict, thr_drop_ms: float = 3.0) -> list[float]:
    """Дистанции начала торможений референса (для маркеров на карте)."""
    out = []
    d, v = ref["d"], ref["v"]
    for i in range(1, len(v)):
        if v[i] < v[i - 1] - thr_drop_ms:
            if not out or d[i] - out[-1] > 80:  # не чаще, чем раз в 80 м
                out.append(round(d[i]))
    return out
