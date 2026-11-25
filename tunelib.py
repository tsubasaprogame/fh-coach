#!/usr/bin/env python3
"""Измерение сетапа из телеметрии: передаточные числа и мощность.

Игра не передаёт настройки тюнинга, но по оборотам/скорости колёс вычисляются
реальные передаточные числа передач (шестерня + главная пара вместе), а по
мощности — форсировка мотора. Снимки хранятся в setups.json по каждой машине —
программа замечает, что в сетапе изменилось между сессиями.

Режим сессии: по счётчику кругов и повторяемости трассы определяем
«гонка/райвалс» (круги по одной трассе) или «свободная езда». Онлайн-гонку
от райвалс по телеметрии отличить нельзя — пакет не содержит режима.
"""
import json
import os
from collections import defaultdict

SETUPS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "setups.json")


def gear_signature(frames) -> dict:
    """{передача: медианное передаточное число} по задней оси под тягой."""
    by_gear = defaultdict(list)
    for f in frames:
        ws = f.get("wheel_speed")
        if not ws:
            continue
        w = (ws[2] + ws[3]) / 2
        if 1 <= f["gear"] <= 10 and f["accel"] > 0.5 and w > 5 and f["speed_ms"] > 10:
            by_gear[f["gear"]].append((f["rpm"] / 60 * 6.283) / w)
    return {str(g): round(sorted(v)[len(v) // 2], 3)
            for g, v in sorted(by_gear.items()) if len(v) >= 30}


def power_signature(frames) -> dict:
    pw = [f["power_w"] for f in frames if f.get("power_w", 0) > 0]
    tq = [f["torque_nm"] for f in frames if f.get("torque_nm", 0) > 0]
    return {
        "power_hp": round(max(pw) / 735.5) if pw else None,
        "torque_nm": round(max(tq)) if tq else None,
        "rpm_max": round(max(f["rpm_max"] for f in frames)) if frames else None,
    }


def snapshot(car: dict, frames) -> dict:
    return {"car_ordinal": car.get("ordinal"),
            "gears": gear_signature(frames),
            **power_signature(frames)}


def _load(path=SETUPS_PATH):
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def _save(db, path=SETUPS_PATH):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=1)


def compare_and_save(car: dict, frames, path=SETUPS_PATH) -> dict:
    """Сравнивает текущий снимок с сохранённым: список изменений сетапа.
    Сохраняет новый снимок. Возвращает {"changes": [...], "snap": {...}}."""
    snap = snapshot(car, frames)
    db = _load(path)
    key = str(car.get("ordinal"))
    prev = db.get(key)
    changes = []
    if prev:
        pg, cg = prev.get("gears", {}), snap["gears"]
        for g in sorted(set(pg) | set(cg), key=int):
            if g in pg and g in cg and abs(pg[g] - cg[g]) / pg[g] > 0.02:
                d = "короче" if cg[g] > pg[g] else "длиннее"
                changes.append(f"{g}-я передача стала {d} ({pg[g]:.2f} → {cg[g]:.2f})")
        if prev.get("power_hp") and snap.get("power_hp") \
                and abs(snap["power_hp"] - prev["power_hp"]) / prev["power_hp"] > 0.03:
            changes.append(f"мощность изменилась: {prev['power_hp']} → {snap['power_hp']} л.с. "
                           "(другой сетап или детали мотора)")
        if prev.get("rpm_max") and snap.get("rpm_max") \
                and abs(snap["rpm_max"] - prev["rpm_max"]) > 200:
            changes.append(f"лимит оборотов: {prev['rpm_max']} → {snap['rpm_max']}")
    db[key] = snap
    _save(db, path)
    return {"changes": changes, "snap": snap, "first": prev is None}


def session_mode(laps_frames) -> str:
    """'гонка/райвалс' — 2+ полных круга; 'свободная езда' — иначе.
    Онлайн vs райвалс по телеметрии не различить."""
    return "гонка/райвалс" if len(laps_frames) >= 2 else "свободная езда"
