#!/usr/bin/env python3
"""Каталог гонок Forza Horizon 6 (Япония) — для удобного именования трасс.

Источник: forza.labsgg.com/all-race-tracks. Названия — как в игре.
Формат: (название, тип, дистанция_мили, кругов).
"""

CATALOG = [
    # --- Уличные гонки (Street Races) ---
    ("Cedar Run Street Race", "street", 4.2, 1),
    ("Daikoku Chase Street Race", "street", 4.2, 1),
    ("Festival Chase Street Race", "street", 4.1, 1),
    ("Hokubu Ascent Street Race", "street", 4.2, 1),
    ("Kita Ine Street Race", "street", 4.1, 1),
    ("Matsumi Climb Street Race", "street", 4.6, 1),
    ("Minami Chase Street Race", "street", 4.6, 1),
    ("Nachi Run Street Race", "street", 3.9, 1),
    ("Norikura Descent Street Race", "street", 3.6, 1),
    ("Okishinaimura Run Street Race", "street", 3.2, 1),
    ("Rainbow Bridge Descent Street Race", "street", 5.3, 1),
    ("River Descent Street Race", "street", 3.8, 1),
    ("Shimanoyama Charge Street Race", "street", 5.2, 1),
    ("Sunflower Charge Street Race", "street", 3.8, 1),
    ("Tokyo City Docks Charge Street Race", "street", 4.0, 1),
    # --- Шоссейные гонки (Road Races) ---
    ("Coastline Sprint", "road", 5.0, 1),
    ("Daikoku Circuit", "road", 3.3, 2),
    ("Electric Town Circuit", "road", 5.5, 2),
    ("Festival Sprint", "road", 4.9, 1),
    ("Highway Circuit", "road", 8.7, 2),
    ("Hokubu Circuit", "road", 4.7, 3),
    ("Irokawa Circuit Road Race", "road", 3.5, 3),
    ("Ito Sprint", "road", 5.8, 1),
    ("Legend Island Circuit", "road", 8.8, 3),
    ("Narai-Juku Circuit", "road", 4.4, 3),
    ("Satta Sprint", "road", 5.1, 1),
    ("Seaside Park Sprint", "road", 4.5, 1),
    ("Shikisai Sprint", "road", 4.8, 1),
    ("Shimanoyama Circuit", "road", 3.4, 5),
    ("Shimanoyama Sprint", "road", 4.0, 1),
    ("Shirakawa Circuit", "road", 4.0, 2),
    ("Tateyama Kurobe Sprint", "road", 3.8, 1),
    ("The Colossus", "road", 23.4, 1),
    ("The Goliath", "road", 53.1, 1),
    ("Venus Sprint", "road", 5.0, 1),
    # --- Тоге (Touge Battles) ---
    ("Arashiyama Takao Touge Race", "touge", 3.0, 1),
    ("Bandai Azuma Touge Race", "touge", 2.9, 1),
    ("Hakone Nanamagari Touge Race", "touge", None, 1),
    ("Mt. Haruna Touge Race", "touge", 4.3, 1),
    ("Norikura Skyline Touge Race", "touge", 3.6, 1),
    # --- Грунтовые (Dirt Races) ---
    ("Airfield Trail", "dirt", 4.2, 1),
    ("Bamboo Forest Scramble", "dirt", 9.3, 3),
    ("Cherry Field Trail", "dirt", 4.5, 1),
    ("Chiheisen Scramble", "dirt", 4.9, 3),
    ("Hirosaki Scramble", "dirt", 5.1, 1),
    ("Hokubu Trail", "dirt", 3.6, 1),
    ("Horizon Stadium Scramble", "dirt", 7.3, 3),
    ("Ine Scramble", "dirt", 5.7, 1),
    ("Ito Trail", "dirt", 4.4, 1),
    ("Kawazu Nanadaru Scramble", "dirt", 7.8, 3),
    ("Kinkaku-ji Trail", "dirt", 3.4, 1),
    ("Legend Island Trail", "dirt", 3.3, 1),
    ("Nukabira Trail", "dirt", 5.0, 1),
    ("Oyashirazu Trail", "dirt", 3.2, 1),
    ("Sekibe Scramble", "dirt", 4.0, 3),
    ("Sotoyama Scramble", "dirt", 5.5, 1),
    ("Sunflower Scramble", "dirt", 5.3, 1),
    ("Taiyaki Scramble", "dirt", 6.7, 1),
    ("Takashiro Trail", "dirt", 3.6, 1),
    ("The Gauntlet", "dirt", 18.7, 1),
    # --- Кросс-кантри (Cross Country) ---
    ("City Docks Cross Country Circuit", "cross", 4.7, 2),
    ("Edogawa Cross Country Circuit", "cross", 5.7, 2),
    ("Izu Cross Country", "cross", 4.8, 1),
    ("Legend Island Cross Country Circuit", "cross", 6.2, 2),
    ("Nangan Cross Country Circuit", "cross", 5.4, 3),
    ("Naruo Cross Country Circuit", "cross", 5.6, 3),
    ("Oka Cross Country Circuit", "cross", 7.2, 3),
    ("Ruriko-ji Cross Country", "cross", 4.1, 1),
    ("Shimanoyama Cross Country", "cross", 4.0, 1),
    ("Shinjuku Gyoen Cross Country", "cross", 3.7, 1),
    ("Snow Forest Cross Country Circuit", "cross", 6.6, 3),
    ("Soni Highlands Cross Country", "cross", 4.9, 1),
    ("Takashiro Cross Country", "cross", 5.5, 1),
    ("Tateyama Alpine Cross Country", "cross", 4.9, 1),
    ("Temple Cross Country", "cross", 4.4, 1),
    ("The Titan", "cross", 14.4, 1),
    ("Wind Farm Cross Country", "cross", 3.9, 1),
    ("Yahikoyama Cross Country", "cross", 3.9, 1),
    # --- События браслетов (Wristband Events) ---
    ("Flight Club", "wristband", 5.4, 1),
    ("Horizon Invitational", "wristband", 4.8, 1),
    ("Horizon Legend", "wristband", 7.2, 1),
    ("Launch Control", "wristband", 5.0, 1),
    ("Mech My Day", "wristband", 5.3, 1),
    ("Off Piste", "wristband", 5.2, 1),
    ("Pier Pressure", "wristband", 4.9, 1),
]

TYPE_NAMES = {
    "street": "Уличная",
    "road": "Шоссе",
    "touge": "Тоге",
    "dirt": "Грунт",
    "cross": "Кросс-кантри",
    "wristband": "Браслет",
    "drag": "Драг",
}


def names() -> list[str]:
    return [c[0] for c in CATALOG]


def find(name: str):
    for c in CATALOG:
        if c[0].lower() == name.lower():
            return c
    return None


def suggest(path_m: float | None = None, n: int = 8) -> list[str]:
    """Ближайшие по длине КРУГА трассы из каталога (path_m — длина следа в метрах).
    Дистанция гонки делится на число кругов."""
    if not path_m:
        return names()[:n]
    km = path_m / 1000.0
    with_len = [(abs((c[2] or 0) * 1.609 / max(1, c[3]) - km), c[0])
                for c in CATALOG if c[2]]
    with_len.sort()
    return [w[1] for w in with_len[:n]]
