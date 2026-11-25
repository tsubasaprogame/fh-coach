#!/usr/bin/env python3
"""Профиль игрока: локальная история сессий вместо «обучения» нейросети.

После каждой сессии обновляем profile.json:
  - по каждой трассе: лучший круг, число сессий, динамика (лучше/хуже);
  - слабые микросектора (где чаще всего потери к референсу);
  - стиль: средний % торможения, блокировки/пробуксовки, шероховатость руля.
Этот контекст подставляется в промпт LLM-советчика (agent.py) — так советы
становятся персональными без какого-либо дообучения модели.
"""
import json
import os

PROFILE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "profile.json")


def load(path: str = PROFILE_PATH) -> dict:
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return {"sessions": 0, "tracks": {}, "style": {}}


def save(p: dict, path: str = PROFILE_PATH):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(p, f, ensure_ascii=False, indent=1)


def record_session(track_name: str | None, analyses, cons: dict,
                   sectors: list[dict] | None, path: str = PROFILE_PATH) -> dict:
    """Обновляет профиль по итогам сессии. sectors — delta.micro_sectors последнего круга."""
    p = load(path)
    p["sessions"] += 1
    a = analyses[-1]

    # стиль — накопительное среднее
    st = p["style"]
    n = p["sessions"]
    for key, val in [("brake_pct", a.brake_pct), ("coast_pct", a.coast_pct),
                     ("steering_roughness", a.steering_roughness),
                     ("locks", a.slip_lock_events), ("spins", a.slip_spin_events)]:
        st[key] = round(st.get(key, 0.0) * (n - 1) / n + val / n, 2)

    if track_name:
        tr = p["tracks"].setdefault(track_name, {
            "sessions": 0, "best_lap": None, "prev_best": None,
            "weak_sectors": {}, "last_laps": 0})
        tr["sessions"] += 1
        tr["last_laps"] = len(analyses)
        if cons and cons.get("best"):
            if tr["best_lap"] is None or cons["best"] < tr["best_lap"]:
                tr["prev_best"] = tr["best_lap"]
                tr["best_lap"] = cons["best"]
        if sectors:
            ws = tr["weak_sectors"]
            for s in sectors:
                if s["lost"] > 0.03:
                    k = str(s["i"])
                    ws[k] = round(ws.get(k, 0.0) + s["lost"], 3)
    save(p, path)
    return p


def context(track_name: str | None, path: str = PROFILE_PATH) -> dict:
    """Компактный контекст для промпта LLM."""
    p = load(path)
    ctx = {"sessions": p["sessions"], "style": p["style"]}
    tr = p["tracks"].get(track_name) if track_name else None
    if tr:
        trend = None
        if tr["best_lap"] and tr["prev_best"]:
            diff = tr["prev_best"] - tr["best_lap"]
            trend = f"{'улучшился' if diff > 0 else 'ухудшился'} на {abs(diff):.3f} с"
        weak = sorted(tr["weak_sectors"].items(), key=lambda kv: -kv[1])[:3]
        ctx["track"] = {"name": track_name, "sessions": tr["sessions"],
                        "best_lap": tr["best_lap"], "trend": trend,
                        "weak_sectors": [int(k) for k, _ in weak]}
    return ctx
