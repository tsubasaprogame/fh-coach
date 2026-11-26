#!/usr/bin/env python3
"""ShiftLib — идеальные точки переключения из телеметрии.

Логика как у инженеров Ф1: переключаться вверх надо там, где мощность
на следующей передаче становится не меньше, чем на текущей. Передаточные
отношения неизвестны, но восстанавливаются из самих данных: в момент
переключения обороты падают с r_hi до r_lo, отношение r_lo/r_hi — это
отношение пар передач. Медиана по всем переключениям даёт честное число.

    python shiftlib.py            # выучить все машины, записать в cars.json
    python shiftlib.py 1046       # одна машина, печать таблицы
"""
import glob
import json
import os
from collections import defaultdict

import carlib

SESSIONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sessions")
MIN_POWER_W = 50000.0        # холостые/костинг не учитываем
BIN = 250.0                  # шаг оборотов в кривой мощности


def _sessions_frames(ordinal: int):
    for path in sorted(glob.glob(os.path.join(SESSIONS, "*.jsonl"))):
        with open(path, encoding="utf-8", errors="ignore") as fh:
            frames = [json.loads(l) for l in fh if l.strip()]
        if frames and (frames[0].get("car") or {}).get("ordinal") == ordinal:
            yield frames


def power_curves(frames_iter):
    """Передача -> обороты -> макс. мощность (верхняя огибающая)."""
    curve = defaultdict(dict)
    ratios = defaultdict(list)   # пара передач -> отношения оборотов
    rps = defaultdict(list)      # передача -> rpm/скорость (стеди-стейт)
    prev = None
    for frames in frames_iter:
        for f in frames:
            g, rpm = f.get("gear"), f.get("rpm")
            pw = f.get("power_w")
            if not g or not rpm or g == 11:
                continue                  # 11 — «межпередачье» в FH6
            v = f.get("speed_ms") or 0
            if v > 5.0 and (f.get("accel") or 0) > 0.5:
                # rpm/v на передаче — отношение пары передач без
                # необходимости ловить момент апшифта
                rps[g].append(rpm / v)
            if prev and g == prev[0] + 1 and rpm < prev[1]:
                r = rpm / prev[1]
                if 0.4 < r < 0.95:
                    ratios[prev[0]].append(r)
            if pw and pw > MIN_POWER_W:
                b = round(rpm / BIN) * BIN
                if pw > curve[g].get(b, (0, 0))[0]:
                    curve[g][b] = (pw, rpm)
            prev = (g, rpm)
    # дополняем отношения пар из rpm/v: медиана по каждой передаче
    rs = {}
    for g, vals in rps.items():
        if len(vals) >= 20:
            vals.sort()
            rs[g] = vals[len(vals) // 2]
    for g in rs:
        if g + 1 in rs and rs[g] > 0:
            r = rs[g + 1] / rs[g]
            if 0.4 < r < 0.95:
                ratios[g].append(r)
    return curve, ratios


def power_peak_rpm(frames_iter) -> int | None:
    """Обороты пика мощности по огибающей ВСЕХ передач. Не «95% отсечки»:
    у старых моторов (Hemi и т.п.) пик сильно ниже максимальных оборотов."""
    curve, _ = power_curves(frames_iter)
    best_pw, best_rpm = 0.0, None
    for g, bins in curve.items():
        if g < 1 or g > 10:
            continue
        for b, (pw, rpm) in bins.items():
            if pw > best_pw:
                best_pw, best_rpm = pw, rpm
    return int(round(best_rpm / 50.0) * 50) if best_rpm else None


def shift_target(car_rec: dict, gear: int, rpm_max: float) -> float:
    """Точка переключения: выученная на передачу -> пик мощности машины ->
    92% макс. оборотов (не 95%: у низкооборотных моторов 95% уже за пиком)."""
    rec = car_rec or {}
    tgt = (rec.get("shift_rpm") or {}).get(str(gear))
    if tgt:
        return float(tgt)
    if rec.get("power_peak_rpm"):
        return float(rec["power_peak_rpm"])
    return 0.92 * rpm_max


def optimal_shifts(ordinal: int) -> dict:
    """{передача: обороты переключения} — точка, где мощность следующей
    передачи догоняет текущую. Если данных мало — пик мощности передачи."""
    curve, ratios = power_curves(_sessions_frames(ordinal))
    out = {}
    gears = sorted(curve)
    for g in gears:
        if g + 1 not in curve or g not in ratios or not ratios[g]:
            continue
        r = sorted(ratios[g])[len(ratios[g]) // 2]      # медианное отношение
        cur = sorted(curve[g].items())                  # (rpm_bin, (pw, rpm))
        nxt = sorted(curve[g + 1].items())
        if not cur or not nxt:
            continue
        nxt_map = {b: v for b, v in nxt}
        best = None
        for b, (pw, rpm) in cur:
            nb = round(b * r / BIN) * BIN
            pw_next = (nxt_map.get(nb) or (0, 0))[0]
            if pw_next and pw_next >= pw * 0.995:       # следующая не хуже
                best = rpm
                break
        if best is None:                                # запасной вариант: пик мощности
            best = max(cur, key=lambda kv: kv[1][0])[1][1]
        if best > 3000:                                 # отсекаем мусор
            out[g] = int(round(best / 50.0) * 50)
    return out


def gear_vmax(frames_iter):
    """Макс. скорость на каждой передаче и макс. обороты — прямо из
    телеметрии любого заезда, обучение мощности не нужно."""
    vmax, rpm_max = {}, 0.0
    for frames in frames_iter:
        for f in frames:
            g = f.get("gear")
            if not g:
                continue
            v = f.get("speed_ms") or 0
            if v > vmax.get(g, 0):
                vmax[g] = v
            if f.get("rpm") and f["rpm"] > rpm_max:
                rpm_max = f["rpm"]
    return vmax, rpm_max


def learn(ordinal: int, verbose: bool = False) -> dict:
    shifts = optimal_shifts(ordinal)
    vmax, rpm_max = gear_vmax(_sessions_frames(ordinal))
    peak = power_peak_rpm(_sessions_frames(ordinal))
    fields = {}
    if shifts:
        fields["shift_rpm"] = shifts
    if vmax:
        fields["gear_vmax"] = {str(g): round(v, 2) for g, v in sorted(vmax.items())}
    if rpm_max:
        fields["rpm_max"] = round(rpm_max, 0)
    if peak:
        fields["power_peak_rpm"] = peak
    if fields:
        carlib.update(ordinal, **fields)
    if verbose:
        name = carlib.display_name(carlib.get(ordinal))
        extra = f" · пик мощности {peak} об/мин" if peak else ""
        print(f"{name}: " + (", ".join(f"{g}→{g+1} @ {r}" for g, r in
                                       sorted(shifts.items())) or "нет данных")
              + extra)
    return shifts


def learn_all():
    seen = set()
    for path in glob.glob(os.path.join(SESSIONS, "*.jsonl")):
        with open(path, encoding="utf-8", errors="ignore") as fh:
            first = fh.readline()
        try:
            o = (json.loads(first).get("car") or {}).get("ordinal")
        except json.JSONDecodeError:
            continue
        if o and o not in seen:
            seen.add(o)
            learn(o, verbose=True)


def shift_quality(frames: list[dict], shift_rpm: dict | None = None,
                  rpm_max: float = 0.0, car_rec: dict | None = None) -> dict:
    """Качество апшифтов заезда: обороты в момент переключения против точки.
    Возвращает сводку и разбор каждого переключения."""
    shift_rpm = {int(k): v for k, v in (shift_rpm or {}).items()}
    if not rpm_max:
        rpm_max = max((f.get("rpm") or 0) for f in frames)
    rec = dict(car_rec or {})
    if shift_rpm:
        rec["shift_rpm"] = {str(k): v for k, v in shift_rpm.items()}
    if not rec.get("power_peak_rpm") and rpm_max:
        rec.setdefault("rpm_max", rpm_max)
    events, g_prev, rpm_in_gear = [], None, 0.0
    for f in frames:
        g, rpm = f.get("gear"), f.get("rpm") or 0
        if g is None or g == 0 or g == 11:
            continue                      # нейтраль/«межпередачье» FH6
        if g_prev is not None and g == g_prev + 1 and g_prev <= 9 \
                and rpm_in_gear > 3000:
            tgt = shift_target(rec, g_prev, rpm_max)
            ratio = rpm_in_gear / tgt
            cls = ("green" if 0.97 <= ratio <= 1.01 else
                   "yellow" if 0.90 <= ratio < 0.97 else
                   "red" if ratio > 1.01 else "early")
            events.append({"gear": g_prev, "rpm": round(rpm_in_gear),
                           "tgt": round(tgt), "cls": cls})
        if g != g_prev:
            rpm_in_gear = rpm
        else:
            rpm_in_gear = max(rpm_in_gear, rpm)
        g_prev = g
    n = len(events)
    score = (sum(1 for e in events if e["cls"] == "green") / n * 100) if n else 0
    by_cls = {c: sum(1 for e in events if e["cls"] == c)
              for c in ("green", "yellow", "red", "early")}
    return {"events": events, "n": n, "score": round(score), "by": by_cls,
            "rpm_max": round(rpm_max)}


def corner_gears(ref_lap: list[dict], last_lap: list[dict],
                 min_corner_speed: float = 220.0) -> list[dict]:
    """Передачи в поворотах: эталонный круг против текущего.
    Повороты берутся из эталона, твоя передача — в той же точке трассы."""
    from analyzer import _find_corners
    KMH = 3.6
    d0 = ref_lap[0]["dist"]
    corners = _find_corners(ref_lap, min_corner_speed)
    if not corners:
        return []
    ref_d = [f["dist"] - d0 for f in ref_lap]
    l0 = last_lap[0]["dist"]
    last_d = [f["dist"] - l0 for f in last_lap]

    def at(dist, lap, dd):
        i = min(range(len(dd)), key=lambda j: abs(dd[j] - dist))
        f = lap[i]
        return f.get("gear"), f["speed_ms"] * KMH

    rows = []
    for n, c in enumerate(corners, 1):
        d = ref_d[c.apex_idx]
        rg, rv = ref_lap[c.apex_idx].get("gear"), c.min_speed_kmh
        lg, lv = at(d, last_lap, last_d)
        rows.append({"n": n, "dist": round(d), "ref_gear": rg,
                     "ref_speed": round(rv), "gear": lg,
                     "speed": round(lv), "mismatch": lg != rg})
    return rows


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1:
        learn(int(sys.argv[1]), verbose=True)
    else:
        learn_all()
