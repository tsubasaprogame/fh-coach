#!/usr/bin/env python3
"""Эталонные времена и подсказки по всем трассам FH6.

Реальные топ-времена зависят от класса машины, поэтому эталон считается
моделью: средняя скорость топового пилота (уровень топ-5% райвалс) на
хорошо собранной машине A–S1 класса по типу трассы. Модель откалибрована
по известной точке: Narai-Juku Circuit, круг 2.36 км, топ ≈ 46.5 с
(≈183 км/ч по кругу).

benchmark(name) -> {"seconds": float, "per": "круг"|"гонка", "lap_km": float,
                    "type": str, "note": str}
tips(name)     -> [строки-советы для тренера/агента]
"""
from tracks_catalog import CATALOG, TYPE_NAMES, find

# Средняя скорость топ-пилота (км/ч) по типам трасс.
# Калибровка: road/circuit = 183 (Narai-Juku 46.5 с на 2.36 км).
_SPEED_TOP = {
    ("road", True): 183,    # кольцо
    ("road", False): 170,   # спринт A→B (старт с места)
    ("street", True): 158,
    ("street", False): 148,
    ("touge", False): 115,  # тоге — всегда спринт
    ("dirt", True): 108,
    ("dirt", False): 100,
    ("cross", True): 95,
    ("cross", False): 88,
    ("wristband", True): 155,
    ("wristband", False): 145,
}

# Подсказки по типу трассы (используются, если нет специфических).
_TYPE_TIPS = {
    "road": [
        "Шоссе: приоритет — скорость на выходе из медленных поворотов, на прямых всё решает она.",
        "Тормози в коридоре, не бойся срезать поребрики — игра за это не штрафует.",
        "Сетап: даунфорс чуть ниже середины, Final Drive под максималку самой длинной прямой.",
    ],
    "street": [
        "Уличная: стены и трафик — ошибка стоит дороже, чем 0.2 с в повороте. Езжай на 98%.",
        "Барьеры можно использовать как опору (wall-ride) в медленных поворотах — это легально в FH.",
        "Сетап: мягче ARB и пружины — уличное покрытие неровное.",
    ],
    "touge": [
        "Тоге: связки важнее отдельных поворотов — жертвуй входом ради выхода на следующую прямую.",
        "На спуске тормози раньше: перегруз передка съедает резину за 2–3 поворота.",
        "Сетап: короче передачи (Final Drive +10–15%), больше daunфорс сзади.",
    ],
    "dirt": [
        "Грунт: управляемое скольжение быстрее чистой траектории — вход с перебором, газ рано.",
        "Тормози по прямой до поворота; на грунте торможение в повороте = потеря передка.",
        "Сетап: мягкая подвеска, дифференциал accel ~70%, давление в шинах ниже.",
    ],
    "cross": [
        "Кросс-кантри: прыжки — главный фактор. Приземляйся ровно, газ перед прыжком отпусти.",
        "Деревья и камни не прощают — держи запасную траекторию.",
        "Сетап: длинный ход подвески, мягкие пружины, защита от пробоев бампером.",
    ],
    "wristband": [
        "Событие браслета: формат смешанный — ищи, где теряешь против своей дельты, и работай по секторам.",
    ],
}

# Специфические подсказки по конкретным трассам (дополняют типовые).
_SPECIFIC_TIPS = {
    "Narai-Juku Circuit": [
        "Нарай-дзюку: ключевые сектора — S4, S9, S10. Все решает минимальная скорость в апексе: не перетормаживай, тормози позже и отпускай раньше.",
        "Длинный выход на финишную прямую — приоритет №1: лучше поздний апекс и полный газ на выходе.",
        "Эталон топа ≈ 46.5 с на A-классе. Держи S9 минимум ≥130 км/ч — это −0.5 с к кругу.",
    ],
    "The Goliath": [
        "Голиаф (53 мили): гонка на износ — первая половина в ритме 98%, атака после середины.",
        "Сетап: строго максимальная скорость, Final Drive длиннее, топливная экономика в FH не нужна, но стабильность на 250+ км/ч — да.",
    ],
    "The Colossus": [
        "Колосс: похож на Голиаф, но короче — можно атаковать с первого километра.",
    ],
    "Highway Circuit": [
        "Хайвей: самая длинная прямая в игре — максималка решает 60% времени круга. Ставь минимальный даунфорс.",
        "Шикана в конце прямой: торможение с 300+ км/ч — начинай на ориентире за ~300 м.",
    ],
    "Rainbow Bridge Descent Street Race": [
        "Радужный мост: длинный спуск, тормоза перегреваются (условно) — тормози коротко и сильно, а не долго и слабо.",
    ],
    "Norikura Descent Street Race": [
        "Спуск Норикуры: вес смещён вперёд — зад лёгкий, вход в повороты с запасом, иначе занос на выходе.",
    ],
    "Mt. Haruna Touge Race": [
        "Харуна (тоге): серия шпилек — общий принцип 'медленно вошёл — быстро вышел', скорость в самой шпильке не важна.",
    ],
    "Hakone Nanamagari Touge Race": [
        "Хаконе Нанамагари: 'семь поворотов' — ритм важнее скорости, найди один темп и держи.",
    ],
    "The Gauntlet": [
        "Перчатка (грунт, 18.7 миль): длиннейшая грунтовка — стабильность важнее пиков, прыжки приземляй ровно.",
    ],
    "The Titan": [
        "Титан (кросс, 14.4 мили): главный совет — не ломай машину о прыжки в первой половине, отыгрыш будет.",
    ],
    "Daikoku Circuit": [
        "Дайкоку: короткое техничное кольцо — идеальные траектории важнее риска, ошибка в одной связке стоит 0.3 с.",
    ],
    "Electric Town Circuit": [
        "Электрик-таун: городское, узкое — поздние апексы, защита выходов.",
    ],
}


# Алиасы: как трасса может называться в локальной базе (русские/короткие имена)
_ALIASES = {
    "нарай-дзюку": "Narai-Juku Circuit",
    "нарай": "Narai-Juku Circuit",
    "narai-juku": "Narai-Juku Circuit",
    "голиаф": "The Goliath",
    "колосс": "The Colossus",
    "титан": "The Titan",
    "перчатка": "The Gauntlet",
}


def _entry(name: str):
    e = find(name)
    if e:
        return e
    canon = _ALIASES.get((name or "").strip().lower())
    return find(canon) if canon else None


def benchmark(name: str) -> dict | None:
    """Эталонное время 'в топе' для трассы. Для колец — за круг,
    для спринтов — за весь проезд. Оценка по модели, не официальный рекорд."""
    e = _entry(name)
    if not e:
        return None
    _, ttype, miles, laps = e
    if not miles:
        return None
    km = miles * 1.609
    is_circuit = laps > 1
    speed = _SPEED_TOP.get((ttype, is_circuit)) or _SPEED_TOP.get((ttype, False))
    if not speed:
        return None
    dist = km / laps if is_circuit else km
    secs = dist / speed * 3600
    return {
        "seconds": round(secs, 1),
        "per": "круг" if is_circuit else "гонка",
        "lap_km": round(dist, 2),
        "type": TYPE_NAMES.get(ttype, ttype),
        "note": f"оценка модели: топ ≈ {speed} км/ч средней на {TYPE_NAMES.get(ttype, ttype).lower()}",
    }


def tips(name: str) -> list[str]:
    e = _entry(name)
    if not e:
        return []
    out = list(_SPECIFIC_TIPS.get(e[0], []))
    out += _TYPE_TIPS.get(e[1], [])
    return out


def info(name: str) -> dict:
    """Всё сразу — для пейлоада ИИ-агента."""
    b = benchmark(name) or {}
    return {**b, "подсказки": tips(name)}


def _fmt(secs: float) -> str:
    mm, ss = divmod(secs, 60)
    return f"{int(mm)}:{ss:04.1f}" if mm >= 1 else f"{ss:.1f} с"


def render(out_path: str) -> str:
    """HTML-справочник: все трассы, эталон топа, подсказки."""
    import os
    groups: dict[str, list] = {}
    for name, ttype, miles, laps in CATALOG:
        groups.setdefault(TYPE_NAMES.get(ttype, ttype), []).append(name)
    blocks = []
    for gname, names in groups.items():
        rows = []
        for n in names:
            b = benchmark(n)
            t = _fmt(b["seconds"]) + " / " + b["per"] if b else "—"
            sp = _SPECIFIC_TIPS.get(n)
            tip = ("<br>".join("• " + x for x in sp)) if sp else \
                "<span class='meta'>общие советы по типу трассы см. в шапке раздела</span>"
            rows.append(f"<tr><td>{n}</td><td>{b['lap_km'] if b else '—'} км</td>"
                        f"<td><b>{t}</b></td><td class='tips'>{tip}</td></tr>")
        type_key = next(c[1] for c in CATALOG if TYPE_NAMES[c[1]] == gname)
        type_tips = "".join(f"<li>{x}</li>" for x in _TYPE_TIPS.get(type_key, []))
        blocks.append(f"<h2>{gname}</h2><ul class='meta'>{type_tips}</ul>"
                      f"<table><tr><th>Трасса</th><th>Длина</th>"
                      f"<th>Эталон топа</th><th>Подсказки</th></tr>{''.join(rows)}</table>")
    html = f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<title>FH Coach — эталоны трасс</title>
<style>
body{{font-family:Segoe UI,system-ui,sans-serif;max-width:1100px;margin:24px auto;padding:0 16px;color:#1a1a1a;background:#fafafa}}
h1{{font-size:24px}} h2{{font-size:18px;margin-top:32px;border-bottom:2px solid #c22;padding-bottom:4px}}
table{{border-collapse:collapse;width:100%;background:#fff}}
td,th{{border:1px solid #ddd;padding:6px 10px;font-size:14px;vertical-align:top}}
th{{background:#222;color:#fff;text-align:left}}
.meta{{color:#666;font-size:13px}}
.tips{{font-size:13px}}
</style></head><body>
<h1>🏁 FH Coach — эталонные времена всех трасс FH6</h1>
<p class="meta">Эталон — оценка модели: средняя скорость топ-пилота (уровень топ-5% райвалс)
на хорошо собранной машине A–S1 класса по типу трассы. Калибровка: Narai-Juku Circuit
2.36 км ≈ 46.5 с (183 км/ч). Для колец — время круга, для спринтов — весь проезд.</p>
{''.join(blocks)}
</body></html>"""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[benchmarks] сохранён: {out_path}")
    return out_path


if __name__ == "__main__":
    import os, sys
    if "--html" in sys.argv:
        render(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "reports", "benchmarks.html"))
    else:
        for name, *_ in CATALOG:
            b = benchmark(name)
            if b:
                print(f"{name:<45} {b['type']:<13} {_fmt(b['seconds']):>9} / {b['per']:<5} ({b['lap_km']} км)")
