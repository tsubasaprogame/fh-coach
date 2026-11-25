#!/usr/bin/env python3
"""Парсеры телеметрии: Forza Horizon 5 (sled) и Forza Horizon 6 (Data Out, 324 байта).

FH6 — официальный формат из документации Xbox Support «Forza Horizon 6 Data Out»
(324 байта, little-endian). Отличия от FH5: блок CarGroup/Smashable сдвигает
позицию/скорость на +12 байт, вводы пилота — целые байты (U8/S8, руль -127..127),
добавлены BestLap/LastLap/CurrentLap/CurrentRaceTime, номер круга — U16.
Порты 5200–5300 в FH6 заняты самой игрой — не используйте.
"""
import struct


def _f32(buf, off):
    return struct.unpack_from("<f", buf, off)[0]


def _i32(buf, off):
    return struct.unpack_from("<i", buf, off)[0]


def _u8(buf, off):
    return buf[off]


def _s8(buf, off):
    v = buf[off]
    return v - 256 if v > 127 else v


# ---------------- Forza Horizon 5 (sled, 324 байта) ----------------

def parse_fh5(buf: bytes) -> dict:
    if len(buf) < 324:
        return {}
    race_on, ts = struct.unpack_from("<II", buf, 0)
    if not race_on:
        return {}
    speed = _f32(buf, 244)
    rpm = _f32(buf, 16)
    rpm_max = _f32(buf, 8)
    if not (0.0 <= speed <= 130.0):
        return {}
    if not (500.0 <= rpm_max <= 20000.0) or rpm < 0 or rpm > rpm_max * 1.2:
        return {}
    return {
        "game": "FH5",
        "ts_ms": ts,
        "lap": _i32(buf, 284),
        "rpm": rpm,
        "rpm_max": rpm_max,
        "speed_ms": speed,
        "pos": [_f32(buf, 232 + 4 * i) for i in range(3)],
        "dist": _f32(buf, 280),
        "accel": _u8(buf, 292) / 255.0,
        "brake": _u8(buf, 293) / 255.0,
        "steer": _f32(buf, 297) if abs(_f32(buf, 297)) <= 1.0 else _f32(buf, 297) / 127.0,
        "gear": _u8(buf, 296),
        "torque_nm": _f32(buf, 252),
        "power_w": _f32(buf, 248),
        "tire_temp_c": [_f32(buf, 256 + 4 * i) for i in range(4)],
        "slip_ratio": [_f32(buf, 84 + 4 * i) for i in range(4)],
        "slip_combined": [_f32(buf, 180 + 4 * i) for i in range(4)],
        "wheel_speed": [_f32(buf, 100 + 4 * i) for i in range(4)],
        "car": {"ordinal": _i32(buf, 212), "class": _i32(buf, 216), "pi": _i32(buf, 220),
                "drivetrain": _i32(buf, 224)},
        "best_lap": None, "last_lap": None, "current_lap": None,
        "race_time": None,  # у FH5 (sled) гоночных часов нет
    }


# ---------------- Forza Horizon 6 (Data Out, 324 байта) ----------------
# Смещения по официальной документации FH6.

def parse_fh6(buf: bytes) -> dict:
    if len(buf) < 324:
        return {}
    race_on = _i32(buf, 0)
    if not race_on:
        return {}
    ts_ms = struct.unpack_from("<I", buf, 4)[0]
    speed = _f32(buf, 256)
    rpm = _f32(buf, 16)
    rpm_max = _f32(buf, 8)
    race_time = _f32(buf, 308)
    # валидация: отсеивает пакеты FH5 (в FH5 область CurrentRaceTime нулевая,
    # а время гонки FH6 идёт вместе с TimestampMS)
    if not (0.0 <= speed <= 130.0):
        return {}
    if not (500.0 <= rpm_max <= 20000.0) or rpm < 0 or rpm > rpm_max * 1.2:
        return {}
    if min(_f32(buf, 268 + 4 * i) for i in range(4)) < 0:
        return {}
    if ts_ms > 5000 and race_time < 0.5:
        return {}
    return {
        "game": "FH6",
        "ts_ms": ts_ms,
        "lap": struct.unpack_from("<H", buf, 312)[0],
        "rpm": rpm,
        "rpm_max": rpm_max,
        "speed_ms": speed,
        "pos": [_f32(buf, 244 + 4 * i) for i in range(3)],
        "dist": _f32(buf, 292),
        "accel": _u8(buf, 315) / 255.0,
        "brake": _u8(buf, 316) / 255.0,
        "steer": _s8(buf, 320) / 127.0,
        "gear": _u8(buf, 319),
        "torque_nm": _f32(buf, 264),
        "power_w": _f32(buf, 260),
        "tire_temp_c": [_f32(buf, 268 + 4 * i) for i in range(4)],
        "slip_ratio": [_f32(buf, 84 + 4 * i) for i in range(4)],
        "slip_combined": [_f32(buf, 180 + 4 * i) for i in range(4)],
        "wheel_speed": [_f32(buf, 100 + 4 * i) for i in range(4)],
        "car": {"ordinal": _i32(buf, 212), "class": _i32(buf, 216), "pi": _i32(buf, 220),
                "drivetrain": _i32(buf, 224)},
        "best_lap": _f32(buf, 296) or None,
        "last_lap": _f32(buf, 300) or None,
        "current_lap": _f32(buf, 304) or None,
        "race_time": race_time,   # гоночные часы: ревайнд/рестарт виден по ходу назад
    }


def parse_auto(buf: bytes) -> dict:
    """Определяет игру по пакету. Оба формата — 324 байта; FH6 отличается наличием
    валидных времен кругов и CarGroup. Пробуем FH6-парсер, при нулевой скорости
    и подозрительных данных — FH5."""
    f6 = parse_fh6(buf)
    if not f6:
        return parse_fh5(buf)
    return f6


PARSERS = {"fh5": parse_fh5, "fh6": parse_fh6, "auto": parse_auto}
