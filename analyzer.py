#!/usr/bin/env python3
"""FH5 Coach — анализатор заезда: круги, сектора, стиль, потенциал."""
import json
import math
from dataclasses import dataclass, field

KMH = 3.6


def load_log(path: str) -> list[dict]:
    frames = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                frames.append(json.loads(line))
    frames.sort(key=lambda x: x["ts_ms"])
    return frames


def clean_rewinds(frames: list[dict]) -> list[dict]:
    """Убирает «отмотанные» кадры после ревайнда: когда гоночные часы идут
    назад, выкидываем из хвоста кадры с большим временем — они отменены.
    Кадры без гоночных часов (FH5) пропускаем как есть."""
    out: list[dict] = []
    for f in frames:
        rt = f.get("race_time")
        if rt is not None:
            while out and out[-1].get("race_time") is not None \
                    and out[-1]["race_time"] > rt + 0.05:
                out.pop()
        out.append(f)
    return out


def split_events(frames: list[dict]) -> list[list[dict]]:
    """Разрез сессии на заезды по рестарту гоночных часов
    (часы <1.5 с после >3 с — новый заезд). FH5: вся сессия одним куском."""
    events: list[list[dict]] = []
    cur: list[dict] = []
    prev_rt = None
    for f in frames:
        rt = f.get("race_time")
        if rt is not None and prev_rt is not None and rt < 1.5 and prev_rt > 3 and cur:
            events.append(cur)
            cur = []
        cur.append(f)
        if rt is not None:
            prev_rt = rt
    if cur:
        events.append(cur)
    return events


def split_laps(frames: list[dict]) -> list[list[dict]]:
    """Группировка по номеру круга; выкидываем неполные (влеты/пит-лейн)."""
    laps: dict[int, list[dict]] = {}
    for fr in frames:
        laps.setdefault(fr["lap"], []).append(fr)
    out = []
    for lap in sorted(laps):
        lf = laps[lap]
        if len(lf) < 30:  # слишком короткий — мусор
            continue
        out.append(lf)
    return out


def lap_time(lap: list[dict]) -> float:
    if len(lap) < 2:
        return 0.0
    dt = lap[-1]["ts_ms"] - lap[0]["ts_ms"]
    return dt / 1000.0


def _path_len(lap: list[dict]) -> float:
    pts = [(f["pos"][0], f["pos"][2]) for f in lap if f.get("pos")]
    return sum(math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
               for i in range(len(pts) - 1)) if len(pts) > 1 else 0.0


def complete_laps(laps_frames: list[list[dict]], min_frac: float = 0.7) -> list[list[dict]]:
    """Отбрасывает обрезанные круги (финишный заезд в пит-лейн, вылет):
    круг «полный», если его след не короче min_frac от самого длинного."""
    if not laps_frames:
        return []
    longest = max(_path_len(l) for l in laps_frames)
    if longest <= 0:
        return laps_frames
    return [l for l in laps_frames if _path_len(l) >= longest * min_frac]


@dataclass
class Corner:
    idx: int
    min_speed_kmh: float
    apex_idx: int
    brake_start_idx: int | None
    brake_speed_kmh: float | None
    trail_brake: bool = False


@dataclass
class LapAnalysis:
    lap_no: int
    time_s: float
    top_speed_kmh: float = 0.0
    avg_speed_kmh: float = 0.0
    full_throttle_pct: float = 0.0
    brake_pct: float = 0.0
    coast_pct: float = 0.0
    steering_roughness: float = 0.0     # средн. |d(steer)/dt| — пилотаж
    throttle_roughness: float = 0.0
    slip_lock_events: int = 0           # блокировки тормозами (slip_combined < -0.25)
    slip_spin_events: int = 0           # пробуксовки (slip_ratio > 0.4 на ведущей оси)
    late_apex_count: int = 0
    corners: list[Corner] = field(default_factory=list)
    gear_top: int = 0
    rpm_max: float = 0.0
    rpm_at_top: float = 0.0             # обороты в конце самой длинной прямой
    rpm_limiter_hits: int = 0
    tire_temp_avg: list[float] = field(default_factory=list)


def _find_corners(lap: list[dict], min_corner_speed: float) -> list[Corner]:
    """Поворот = локальный минимум скорости ниже порога, окружённый возрастанием."""
    speeds = [f["speed_ms"] * KMH for f in lap]
    corners = []
    n = len(speeds)
    for i in range(2, n - 2):
        if speeds[i] >= min_corner_speed:
            continue
        if speeds[i] <= speeds[i - 1] and speeds[i] <= speeds[i + 1] and \
           speeds[i] < speeds[i - 2] and speeds[i] < speeds[i + 2] and \
           speeds[i] == min(speeds[max(0, i - 15):i + 15]):
            corners.append(Corner(idx=i, min_speed_kmh=speeds[i], apex_idx=i,
                                  brake_start_idx=None, brake_speed_kmh=None))
    return corners


def analyze_lap(lap: list[dict], lap_no: int) -> LapAnalysis:
    a = LapAnalysis(lap_no=lap_no, time_s=lap_time(lap))
    speeds = [f["speed_ms"] * KMH for f in lap]
    n = len(lap)
    a.top_speed_kmh = max(speeds)
    a.avg_speed_kmh = sum(speeds) / n
    a.full_throttle_pct = 100 * sum(1 for f in lap if f["accel"] > 0.95) / n
    a.brake_pct = 100 * sum(1 for f in lap if f["brake"] > 0.1) / n
    a.coast_pct = 100 * sum(1 for f in lap if f["accel"] < 0.05 and f["brake"] < 0.05) / n

    # Плавность управления (производные по времени)
    ds = [abs(lap[i + 1]["steer"] - lap[i]["steer"]) for i in range(n - 1)]
    dt_ = [max(0.001, (lap[i + 1]["ts_ms"] - lap[i]["ts_ms"]) / 1000) for i in range(n - 1)]
    a.steering_roughness = sum(d / t for d, t in zip(ds, dt_)) / (n - 1)
    dg = [abs(lap[i + 1]["accel"] - lap[i]["accel"]) for i in range(n - 1)]
    a.throttle_roughness = sum(d / t for d, t in zip(dg, dt_)) / (n - 1)

    # Блокировки / пробуксовки
    a.slip_lock_events = sum(
        1 for i in range(n) if lap[i]["brake"] > 0.2 and min(lap[i]["slip_combined"]) < -0.25)
    a.slip_spin_events = sum(
        1 for i in range(n) if lap[i]["accel"] > 0.7 and max(lap[i]["slip_ratio"]) > 0.4)

    # КПД коробки: конец самой длинной прямой
    top = speeds.index(a.top_speed_kmh)
    straight = [f for f in lap[max(0, top - 60):top + 1] if f["accel"] > 0.9]
    if straight:
        a.gear_top = straight[-1]["gear"]
        a.rpm_max = straight[-1]["rpm_max"]
        a.rpm_at_top = straight[-1]["rpm"]
        a.rpm_limiter_hits = sum(1 for f in straight if f["rpm"] >= f["rpm_max"] * 0.995)

    # Температура шин (среднее за круг). Forza шлёт Фаренгейты — конвертируем.
    def _tc(f, k):
        t = f["tire_temp_c"][k]
        return (t - 32) * 5 / 9 if t > 150 else t
    for k in range(4):
        a.tire_temp_avg.append(round(sum(_tc(f, k) for f in lap) / n, 1))

    # Повороты
    corners = _find_corners(lap, min_corner_speed=a.avg_speed_kmh * 0.72)
    for c in corners:
        # точка начала торможения перед апексом
        for i in range(c.apex_idx, max(0, c.apex_idx - 120), -1):
            if lap[i]["brake"] < 0.1 and lap[i - 1]["brake"] > 0.3:
                c.brake_start_idx = i
                c.brake_speed_kmh = lap[i]["speed_ms"] * KMH
                # trail braking: тормоз ещё нажат при повороте руля у апекса
                c.trail_brake = lap[c.apex_idx]["brake"] > 0.05
                # поздний апекс: газ открыт после апекса?
                after = any(f["accel"] > 0.6 for f in lap[c.apex_idx:c.apex_idx + 20])
                if not after:
                    a.late_apex_count += 1
                break
    a.corners = corners
    return a


def lap_incidents(lap: list[dict], crash_decel: float = 22.0) -> dict:
    """Удары: резкое замедление (>2.2g) без нажатого тормоза — стена/машина.
    Возвращает {"crashes": n, "worst_decel": м/s²}."""
    crashes = 0
    worst = 0.0
    for i in range(1, len(lap)):
        dt = max(1e-3, (lap[i]["ts_ms"] - lap[i - 1]["ts_ms"]) / 1000)
        decel = (lap[i - 1]["speed_ms"] - lap[i]["speed_ms"]) / dt
        if decel > crash_decel and lap[i]["brake"] < 0.5 and lap[i]["speed_ms"] < 15:
            crashes += 1
        worst = max(worst, decel)
    return {"crashes": crashes, "worst_decel": round(worst, 1)}


def _seg_dist(px, pz, ax, az, bx, bz):
    """Расстояние от точки до отрезка."""
    vx, vz = bx - ax, bz - az
    wx, wz = px - ax, pz - az
    c2 = vx * vx + vz * vz
    t = 0.0 if c2 <= 0 else max(0.0, min(1.0, (wx * vx + wz * vz) / c2))
    return math.hypot(wx - t * vx, wz - t * vz)


def offtrack_time(lap: list[dict], ref_frames: list[dict], thresh_m: float = 9.0) -> float:
    """Секунды вне трассы: позиция дальше thresh_m от контура референс-круга
    (съезд на траву/грязь/срезку). Референс и круг прореживаем для скорости."""
    if not ref_frames or len(lap) < 10:
        return 0.0
    ref = [(f["pos"][0], f["pos"][2]) for f in ref_frames[::8] if f.get("pos")]
    if len(ref) < 20:
        return 0.0
    # стартовый отрезок игнорируем: у референса со стоячего старта там
    # решётка/пит-лейн, которых нет у летучих кругов (ложное «вне трассы»)
    d0 = lap[0]["dist"]
    total = 0.0
    frames = lap[::4]
    for i in range(1, len(frames)):
        f = frames[i]
        if (f["dist"] - d0) % 1e9 < 400:
            continue
        px, pz = f["pos"][0], f["pos"][2]
        d = min(_seg_dist(px, pz, ref[j][0], ref[j][1], ref[j + 1][0], ref[j + 1][1])
                for j in range(len(ref) - 1))
        if d > thresh_m:
            total += max(1e-3, (frames[i]["ts_ms"] - frames[i - 1]["ts_ms"]) / 1000)
    return total


def is_dirty(lap: list[dict], ref_frames: list[dict] | None = None) -> dict:
    """Грязный круг (в райвалс не засчитается): удар или съезд с трассы.
    Возвращает {"dirty": bool, "crashes": n, "offtrack_s": t, "reason": str}."""
    inc = lap_incidents(lap)
    off = offtrack_time(lap, ref_frames) if ref_frames else 0.0
    reasons = []
    if inc["crashes"] >= 1:
        reasons.append(f"удар ×{inc['crashes']}")
    if off > 1.5:
        reasons.append(f"вне трассы {off:.1f} с")
    return {"dirty": bool(reasons), "crashes": inc["crashes"],
            "offtrack_s": round(off, 1), "reason": ", ".join(reasons)}


def is_truncated(lap: list[dict], gap_m: float = 25.0) -> bool:
    """Круг обрезан в начале (счётчик кругов переключился поздно / потеря
    кадров): старт далеко от финиша. Время такого круга занижено —
    для рекордов и призраков он непригоден."""
    if len(lap) < 30:
        return True
    gap = math.hypot(lap[0]["pos"][0] - lap[-1]["pos"][0],
                     lap[0]["pos"][2] - lap[-1]["pos"][2])
    return gap > gap_m


def is_warmup(lap: list[dict]) -> bool:
    """Разогревочный круг: старт с места / с очень малой скорости."""
    return bool(lap) and lap[0]["speed_ms"] * KMH < 30


def conditions(lap_frames: list[dict], baseline_slip: float | None = None) -> dict:
    """Условия заезда из телеметрии (игра их напрямую не шлёт):
    - температура шин: холодные шины = зима/холодный асфальт;
    - доля пробуксовок при полном газе: скользкое покрытие определяем
      ОТНОСИТЕЛЬНО нормы ЭТОЙ машины (baseline_slip, EMA из carlib) —
      мощный задний привод буксует и на сухом, это не дождь.
    Возвращает {"tag": str, "tire_avg_c": float, "slip_pct": float}."""
    temps, slips, n = [], 0, 0
    for f in lap_frames:
        tt = [((t - 32) * 5 / 9 if t > 150 else t) for t in f["tire_temp_c"]]
        temps.append(sum(tt) / 4)
        n += 1
        if f["accel"] > 0.6 and max(f["slip_ratio"]) > 0.35:
            slips += 1
    avg_t = sum(temps) / len(temps) if temps else 0.0
    slip_pct = 100 * slips / n if n else 0.0
    if avg_t < 60:
        tag = "холодно/зима"
    elif baseline_slip is not None and baseline_slip > 0 \
            and slip_pct > baseline_slip * 1.6:
        tag = "скользко (дождь?)"
    elif baseline_slip is None and slip_pct > 30.0:
        tag = "скользко (дождь?)"
    else:
        tag = "сухо"
    return {"tag": tag, "tire_avg_c": round(avg_t, 1), "slip_pct": round(slip_pct, 1)}


def detect_device(frames: list[dict]) -> str:
    """Устройство ввода по телеметрии: у клавиатуры газ/тормоз/руль цифровые
    (только 0 и 1, руль -1/0/+1), у геймпада/руля — аналоговые."""
    n = len(frames)
    if not n:
        return "unknown"
    binary = sum(1 for f in frames if f["accel"] in (0.0, 1.0) and f["brake"] in (0.0, 1.0))
    if binary / n < 0.95:
        return "руль/геймпад"
    step = max(1, n // 3000)
    steers = {round(frames[i]["steer"], 1) for i in range(0, n, step)}
    return "клавиатура" if len(steers) <= 5 else "геймпад"


def consistency(laps: list[LapAnalysis]) -> dict:
    times = [l.time_s for l in laps if l.time_s > 10]
    if len(times) < 2:
        return {}
    avg = sum(times) / len(times)
    spread = max(times) - min(times)
    return {
        "avg": round(avg, 3),
        "best": round(min(times), 3),
        "worst": round(max(times), 3),
        "spread": round(spread, 3),
        "laps": len(times),
        "std": round((sum((t - avg) ** 2 for t in times) / len(times)) ** 0.5, 3),
    }


def theoretical_best(laps: list[LapAnalysis]) -> float | None:
    """Сумма лучших секций не реализуема точно, но по повторам кругов
    оценим нижнюю границу: лучший круг минус типичная потеря на ошибках."""
    times = sorted(l.time_s for l in laps if l.time_s > 10)
    if not times:
        return None
    return round(times[0], 3)


def sector_times(laps_frames: list[list[dict]], n_sectors: int = 3) -> list[list[float]]:
    """Разрез каждого круга на n_sectors по времени; сектора по равным долям дистанции."""
    out = []
    for lap in laps_frames:
        t = lap_time(lap)
        bounds = [lap[int(len(lap) * i / n_sectors)]["ts_ms"] for i in range(1, n_sectors)]
        secs, prev = [], lap[0]["ts_ms"]
        for b in bounds:
            secs.append(round((b - prev) / 1000, 3)); prev = b
        secs.append(round((lap[-1]["ts_ms"] - prev) / 1000, 3))
        out.append(secs)
    return out
