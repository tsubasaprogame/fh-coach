#!/usr/bin/env python3
"""База машин: профили автомобилей по car ordinal из телеметрии.

Телеметрия не передаёт название машины и список деталей — только ordinal,
класс, PI и привод. Поэтому профиль пополняется вручную (один раз на машину)
и сам обогащается фактами из телеметрии: реальная мощность, момент, лимит
оборотов. По ним движок оценивает, сток мотор, апгрейд или свап.

Файл cars.json:
  ordinal -> {name, class_letter, pi, drivetrain, engine ("stock"|"built"|"swap"|"unknown"),
              engine_note, power_stock_hp, parts{...}, notes}
"""
import json
import os

CARS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cars.json")
DRIVETRAINS = {0: "FWD", 1: "RWD", 2: "AWD"}
CLASSES = {0: "D", 1: "C", 2: "B", 3: "A", 4: "S1", 5: "S2", 6: "X"}


def load(path: str = CARS_PATH) -> dict:
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def save(db: dict, path: str = CARS_PATH):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=1)


def get(ordinal: int, path: str = CARS_PATH) -> dict | None:
    return load(path).get(str(ordinal))


def register_stub(car: dict, path: str = CARS_PATH) -> dict:
    """Неизвестная машина — создаём заготовку, чтобы заполнить позже."""
    db = load(path)
    key = str(car.get("ordinal"))
    if key not in db:
        db[key] = {
            "name": f"Неизвестная машина #{key}",
            "class_letter": CLASSES.get(car.get("class"), "?"),
            "pi": car.get("pi"),
            "drivetrain": DRIVETRAINS.get(car.get("drivetrain"), "?"),
            "engine": "unknown", "engine_note": "",
            "power_stock_hp": None, "parts": {}, "notes": "",
        }
        save(db, path)
    return db[key]


def update(ordinal: int, path: str = CARS_PATH, **fields) -> dict:
    db = load(path)
    key = str(ordinal)
    entry = db.setdefault(key, {})
    entry.update(fields)
    save(db, path)
    return entry


def search_name(name: str) -> str:
    """Нормализация имени машины для поиска/сопоставления:
    «2023 Ford F-150 Raptor R (Welcome Pack)» -> «Ford F-150 Raptor R»."""
    import re
    s = re.sub(r"\(.*?\)", "", name)
    s = re.sub(r"^\d{4}\s+", "", s)
    return re.sub(r"\s+", " ", s).strip()


def display_name(car: dict | None, path: str = CARS_PATH) -> str:
    """Имя машины для отчётов: из базы или техническое по телеметрии."""
    if not car:
        return "неизвестная машина"
    prof = get(car.get("ordinal"), path)
    if prof and not prof["name"].startswith("Неизвестная"):
        return prof["name"]
    return (f"class {CLASSES.get(car.get('class'), car.get('class'))}, "
            f"PI {car.get('pi')}, {DRIVETRAINS.get(car.get('drivetrain'), '?')}")


def learn_power(ordinal: int, power_w: float, torque_nm: float, rpm_max: float,
                path: str = CARS_PATH) -> dict:
    """Запоминаем фактические пики мощности/момента из телеметрии."""
    prof = get(ordinal, path)
    if not prof:
        return {}
    meas = prof.setdefault("measured", {})
    meas["power_hp"] = round(max(power_w / 735.5, meas.get("power_hp", 0)))
    meas["torque_nm"] = round(max(torque_nm, meas.get("torque_nm", 0)))
    meas["rpm_max"] = round(rpm_max)
    # оценка мотора, если пользователь ещё не указал вручную
    if prof.get("engine") in (None, "unknown") and prof.get("power_stock_hp"):
        stock = prof["power_stock_hp"]
        if meas["power_hp"] > stock * 1.35:
            prof["engine"] = "built-or-swap"
        elif meas["power_hp"] > stock * 1.1:
            prof["engine"] = "built"
        else:
            prof["engine"] = "stock"
    save(load(path) | {str(ordinal): prof}, path)
    return prof


def learn_conditions(ordinal: int, slip_pct: float, path: str = CARS_PATH) -> dict:
    """Запоминаем типичный уровень пробуксовки машины (EMA) — базовая линия,
    чтобы отличать 'машина буксует сама по себе' от скользкого покрытия."""
    prof = get(ordinal, path)
    if not prof:
        return {}
    base = prof.setdefault("cond_baseline", {})
    prev = base.get("slip_pct")
    base["slip_pct"] = round(slip_pct if prev is None
                             else prev * 0.7 + slip_pct * 0.3, 1)
    base["sessions"] = base.get("sessions", 0) + 1
    save(load(path) | {str(ordinal): prof}, path)
    return prof
