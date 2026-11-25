#!/usr/bin/env python3
"""Spec/сток-детекция: отделяем фиксированные машины (Spec Racing, сток)
от тюнингованных, чтобы статистика и рекорды не смешивались.

Признак: PI из телеметрии == стоковому PI машины (любой тюнинг меняет PI).
Стоковые PI — из официального списка forza.net/fh6cars; таблица пополняется.

is_spec(car) -> True/False/None (None — стоковый PI неизвестен).
"""
import json
import os

# ordinal -> стоковый PI (forza.net/fh6cars)
STOCK_PI = {
    3847: 669,   # 2024 Ford Mustang Dark Horse
    3760: 737,   # 2022 Porsche 718 Cayman GT4 RS
    261: 644,    # 1995 Porsche 911 GT2
    # Spec Racing Series 6 (фиксированный сетап, доступны всем):
    # Ferrari F40, Lamborghini Essenza SCV12, Mazda Furai, Saleen S7 LM,
    # Audi R8 V10 GT RWD, Alfa Romeo SE 048SP, Nissan Skyline GT-R BNR32 Gr.A
    # — добавим стоковые PI по мере появления в телеметрии.
}


def is_spec(car: dict) -> bool | None:
    ord_, pi = (car or {}).get("ordinal"), (car or {}).get("pi")
    if ord_ not in STOCK_PI:
        return None
    return pi == STOCK_PI[ord_]


def spec_tag(car: dict) -> str:
    """Короткая метка для таблиц: SPEC / ТЮН / ''."""
    s = is_spec(car)
    return "SPEC" if s is True else ("тюн" if s is False and car.get("pi") else "")
