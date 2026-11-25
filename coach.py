#!/usr/bin/env python3
"""FH Coach — тренер: рекомендации по стилю и тюнингу на основе анализа.

build_report принимает опциональный профиль машины (carlib) и сам определяет
режим езды: грип или дрифт (Narai-Juku и т.п.) — советы различаются.
Пороги температур шин — в °C (analyzer конвертирует из °F телеметрии).
"""
from analyzer import LapAnalysis

DRIVETRAINS = {0: "FWD", 1: "RWD", 2: "AWD"}


def _is_drift(a: LapAnalysis) -> bool:
    """Дрифт-сессия: сотни пробуксовок на круг при малом торможении
    и очень рваном руле — это стиль, а не ошибки."""
    return (a.slip_spin_events > 300 and a.brake_pct < 15
            and a.steering_roughness > 5)


def style_tips(a: LapAnalysis, car: dict | None = None) -> list[str]:
    tips = []
    dt = (car or {}).get("drivetrain")
    drift = _is_drift(a)

    if drift:
        tips.append(f"Дрифт-режим: {a.slip_spin_events} эпизодов срыва задка при "
                    f"{a.brake_pct:.0f}% торможения — советы по грип-пилотажу не применяю. "
                    "Смотри дельту секторов: в дрифте время решает связность зон — "
                    "переходы между поворотами без выпрямления руля.")
        if a.coast_pct > 10:
            tips.append(f"{a.coast_pct:.0f}% круга без газа — в дрифте это обрыв связки. "
                        "Держи поддерживающий газ между зонами, не бросай педаль.")
        return tips  # остальные «грип»-метрики в дрифте не валидны

    if a.brake_pct > 25:
        tips.append(f"Тормозите {a.brake_pct:.0f}% круга — многовато. Попробуйте отпускать тормоз раньше "
                    "и брать больше скорости на выходе (late apex).")
    if a.coast_pct > 20:
        tips.append(f"{a.coast_pct:.0f}% круга без газа и тормоза — «парусите». Добавьте плавный газ "
                    "сразу после апекса: время набирается на выходе из поворотов.")
    if a.slip_lock_events > 10:
        tips.append(f"Зафиксировано {a.slip_lock_events} блокировок колёс под торможением. "
                    "Смягчите нажатие тормоза в начале зоны (без ABS это потеря тормозного пути и стабильности).")
    if a.slip_spin_events > 15:
        if dt == "AWD" or dt == 2:
            tips.append(f"{a.slip_spin_events} эпизодов пробуксовки — на полном приводе это значит, что газ "
                        "подаётся до распрямления руля. AWD прощает, но время съедает: позже газ, раньше выпрямление.")
        else:
            tips.append(f"{a.slip_spin_events} эпизодов пробуксовки при ускорении. Подавайте газ прогрессивно, "
                        "особенно на низких передачах и выходе из медленных поворотов.")
    if a.steering_roughness > 1.2:
        tips.append("Руль подаётся рывками (высокая «шероховатость»). Плавный, одно движение — в поворот, "
                    "одно — из поворота. Резкие доводки теряют сцепление.")
    if a.throttle_roughness > 0.9:
        tips.append("Газ «прыгает» — работайте над плавностью. Представьте, что на педали яйцо.")
    slow = [c for c in a.corners if c.brake_start_idx is not None and c.brake_speed_kmh is not None]
    if slow:
        early = [c for c in slow if c.brake_speed_kmh > c.min_speed_kmh * 2.2]
        if len(early) >= 2:
            tips.append(f"В {len(early)} поворотах торможение начинается заметно рано "
                        "(скорость в начале торможения сильно выше скорости в апексе). "
                        "Попробуйте тормозить на 5–10 м позже.")
        no_trail = [c for c in slow if not c.trail_brake]
        if len(no_trail) >= 2:
            tips.append(f"В {len(no_trail)} поворотах тормоз полностью отпускается до апекса. "
                        "Лёгкий trail braking (10–20% тормоза до вершины) помогает машине вращаться.")
    return tips


def tuning_tips(a: LapAnalysis, car: dict | None = None) -> list[str]:
    tips = []
    drift = _is_drift(a)
    dt = (car or {}).get("drivetrain")
    engine = (car or {}).get("engine")
    rpm_lim = a.rpm_max or (car or {}).get("measured", {}).get("rpm_max", 0)

    if a.rpm_limiter_hits > 5 and rpm_lim:
        tips.append(f"На прямых упираетесь в отсечку ({a.rpm_at_top:.0f} об/мин, {a.gear_top}-я передача): "
                    "удлините финальную передачу или всю коробку (спортивная/гоночная КПП, ползунок "
                    "'Final Drive' вправо). Если отсечка только на одной прямой — удлините одну верхнюю передачу.")
    elif a.rpm_at_top and rpm_lim and a.rpm_at_top < rpm_lim * 0.85:
        tips.append(f"В конце прямой {a.rpm_at_top:.0f} об/мин при лимите {rpm_lim:.0f} — передачи слишком "
                    "длинные, мотор «не доезжает» до пика мощности. Укоротите Final Drive.")
    if engine in ("built", "built-or-swap"):
        tips.append("Мотор форсирован: без полного апгрейда охлаждения и трансмиссии мощность "
                    "убивает шины и коробку. Проверьте, что стоят гоночные КПП и дифференциал.")

    if a.tire_temp_avg:
        t_min, t_max = min(a.tire_temp_avg), max(a.tire_temp_avg)
        if t_max - t_min > 12:
            tips.append(f"Разброс температур шин {t_min:.0f}–{t_max:.0f}°C между осями/сторонами: "
                        "проверьте развал-схождение и давление (в FH6 давление влияет на пятно контакта).")
        if t_max < 75:
            tips.append(f"Шины недогреты ({t_max:.0f}°C пик) — сцепления меньше. Поднимите давление "
                        "на 0.2–0.3 бара или езжайте агрессивнее на прогреве.")
        elif t_min > 105:
            if drift:
                tips.append(f"Шины {t_min:.0f}–{t_max:.0f}°C — для дрифта нормально, но это жрёт резину "
                            "и замедляет связки. Чуть поднимите заднее давление для более лёгкого срыва.")
            else:
                tips.append(f"Шины перегреты ({t_min:.0f}°C минимум) — скатываются. Снизьте давление "
                            "на 0.2–0.3 бара.")

    if drift:
        if (dt == "AWD" or dt == 2):
            tips.append("Дрифт на AWD: сместите раздачу дифференциала назад (70–80% на зад), "
                        "accel lock 80–100% сзади — так машина держит угол без постоянного газа в пол.")
        tips.append("Дрифт-сетап: заднее давление чуть выше переднего (легче срыв), "
                    "больше развала спереди (пятно контакта в угле), короткие передачи — "
                    "мотор должен жить у отсечки, а не проваливаться.")
        return tips

    if a.slip_lock_events > 10:
        tips.append("Частые блокировки: сместите баланс тормозов назад (Brake Bias −2…−4%) или смягчите "
                    "давление тормозов, если без ABS.")
    if a.slip_spin_events > 15:
        if dt == "AWD" or dt == 2:
            tips.append("Пробуксовки на AWD: сместите раздатку сильнее назад (60–65%) и добавьте "
                        "accel lock заднего диффа — меньше мощности уйдёт в дым спереди.")
        else:
            tips.append("Пробуксовки на тяге: увеличьте preload дифференциала (Acceleration 5–10%) "
                        "или смягчите газ на низких передачах.")
    if not tips:
        tips.append("С точки зрения телеметрии сетап близок к оптимуму — основной запас времени в пилотаже, "
                    "а не в тюнинге.")
    return tips


def device_tips(device: str | None, a: LapAnalysis) -> list[str]:
    """Советы, зависящие от устройства ввода."""
    tips = []
    if device == "клавиатура":
        tips.append("Ввод с клавиатуры (газ/тормоз/руль — кнопки): советы по дозированию педалей "
                    "неприменимы. Играйте частыми короткими нажатиями (tapping) для удержания угла "
                    "и включите в FH6 ABS — без аналогового тормоза он только помогает.")
        if a.steering_roughness > 1.2:
            tips.append("Резкий руль — особенность клавиатуры, а не ошибка. В настройках FH6 "
                        "(Advanced Controls) уменьшите скорость поворота руля и добавьте "
                        "линейности — ввод станет мягче без потери реакции.")
    elif device == "геймпад":
        tips.append("Геймпад: стики и курки аналоговые, но ход короткий — в настройках FH6 "
                    "поднимите мёртвую зону внутреннюю до 5–8% и настройте внешнюю так, чтобы "
                    "100% достигалось до упора.")
    return tips


def build_report(laps: list[LapAnalysis], consistency: dict, best: float | None,
                 car: dict | None = None, device: str | None = None) -> dict:
    tips = []
    if laps:
        tips += style_tips(laps[-1], car)
        tips += tuning_tips(laps[-1], car)
        tips += device_tips(device, laps[-1])
    # на клавиатуре советы про плавность педалей и trail braking бесполезны — убираем
    if device == "клавиатура":
        tips = [t for t in tips
                if "trail braking" not in t and "на педали яйцо" not in t
                and "Смягчите нажатие тормоза" not in t and "Подавайте газ прогрессивно" not in t]
    if consistency.get("spread", 0) > 2.0:
        tips.insert(0, f"Разброс кругов {consistency['spread']:.1f} c — концентрируйтесь на повторяемости "
                        "прежде чем гнаться за одним быстрым кругом: одинаковые точки торможения каждый круг.")
    return {"tips": tips}
