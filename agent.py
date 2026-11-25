#!/usr/bin/env python3
"""AI-советчик: Ollama поверх детерминированного анализа.

Движок (analyzer/delta/profile) находит ЧТО и ГДЕ — точные цифры.
LLM получает их компактным JSON и объясняет ПОЧЕМУ и КАК исправить.
Если Ollama не запущена — молча отдаём шаблонные советы coach.py.

    from agent import advise_or_fallback
    text, used_llm = advise_or_fallback(payload)
"""
import json
import urllib.request

OLLAMA_URL = "http://localhost:11434"
# приоритет выбора модели: качество -> скорость
MODEL_PREFERENCE = ["qwen3:14b", "qwen3:4b", "qwen3.5:4b", "qwen2.5:7b"]
TIMEOUT = 120


def _find_ollama_exe() -> str | None:
    import os
    cands = [
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe"),
        r"C:\Program Files\Ollama\ollama.exe",
    ]
    for c in cands:
        if c and os.path.exists(c):
            return c
    return None


def _try_start_ollama():
    """Молча поднимаем ollama serve, если сервер не отвечает."""
    import os
    import subprocess
    exe = _find_ollama_exe()
    if not exe:
        return
    try:
        subprocess.Popen([exe, "serve"],
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def ollama_models(timeout: float = 2.0, autostart: bool = True) -> list[str]:
    """Список моделей Ollama; пустой список — сервер недоступен.
    При autostart сначала пробуем запустить сервер."""
    for attempt in range(2):
        try:
            with urllib.request.urlopen(OLLAMA_URL + "/api/tags", timeout=timeout) as r:
                data = json.loads(r.read().decode())
            return [m["name"] for m in data.get("models", [])]
        except Exception:
            if attempt == 0 and autostart:
                _try_start_ollama()
                import time
                time.sleep(2.5)
            else:
                return []
    return []


def build_payload(track: str | None, car: dict | None, cons: dict | None,
                  sectors: list[dict] | None, losses: list[dict] | None,
                  style: dict | None, profile_ctx: dict | None,
                  ghost_name: str | None = None, device: str | None = None) -> dict:
    track_info = {}
    if track:
        try:
            from track_benchmarks import info
            track_info = info(track)
        except Exception:
            pass
    return {
        "трасса": track or "неизвестна",
        "о_трассе": track_info,
        "эталон": ghost_name or "свой лучший круг",
        "машина": car or {},
        "ввод": device or "неизвестно",
        "сводка_кругов": cons or {},
        "профиль_игрока": profile_ctx or {},
        "стиль_сейчас": style or {},
        "худшие_сектора": losses or [],
        "все_сектора": sectors or [],
    }


_SYSTEM = (
    "Ты — тренер по Forza Horizon 6. Это ИГРА, не реальность: физика аркадно-симовая, "
    "машины прощают ошибки, дрифт в FH6 — легальная и часто быстрая техника, шины греются "
    "условно, сетап настраивается ползунками (Final Drive, Brake Bias, дифференциал "
    "accel/decel, развал, давление, ARB) в меню тюнинга игры, а не как в жизни. "
    "Не переноси реальную гоночную физику напрямую: советуй в терминах игры и её меню.\n"
    "Особенности телеметрии игры: температура шин приходит в °F (уже переведена в °C), "
    "slip/spin в дрифте — норма, а не ошибка; ввод с клавиатуры цифровой (газ/тормоз "
    "только 0/100%, trail braking невозможен).\n"
    "Тебе дают JSON: микросектора трассы с потерями к эталону (lost, секунды; "
    "v_min/v_min_ref — мин. скорость игрока и эталона на участке), стиль пилота, "
    "профиль с историей и слабыми секторами, машину с мотором и приводом, устройство ввода.\n"
    "Поле «о_трассе»: seconds — эталонное время топ-пилота (seconds/per), "
    "и «подсказки» — проверенные советы именно по этой трассе и её типу. "
    "Если время игрока далеко от эталона топа — скажи, сколько примерно секунд "
    "и где он теряет; используй подсказки трассы как основу советов.\n"
    "Дай 3–4 коротких совета на русском: по одному на каждый худший сектор (что менять "
    "в траектории или вводе: торможение, апекс, выход, связка) и, если уместно, один совет "
    "по сетапу в терминах ползунков FH6 с конкретными направлениями. Учитывай устройство "
    "ввода и привод. Опирайся только на цифры из JSON — не выдумывай повороты и детали, "
    "которых нет в данных. Каждый совет — одно предложение, начинай с «•»."
)


def pick_model(models: list[str]) -> str | None:
    """Первая доступная модель из предпочтительных, иначе любая установленная."""
    for want in MODEL_PREFERENCE:
        for have in models:
            if have.split(":")[0] == want.split(":")[0] and have == want:
                return have
    for want in MODEL_PREFERENCE:
        for have in models:
            if have.startswith(want.split(":")[0]):
                return have
    return models[0] if models else None


def advise(payload: dict, model: str | None = None, timeout: float = TIMEOUT) -> str:
    models = ollama_models()
    if not models:
        raise RuntimeError("Ollama недоступна (localhost:11434)")
    model = model or pick_model(models)
    body = json.dumps({
        "model": model,
        "system": _SYSTEM,
        "prompt": "Данные сессии:\n" + json.dumps(payload, ensure_ascii=False, indent=1),
        "stream": False,
        "think": False,          # qwen3: не тратить токены на скрытые размышления
        "options": {"temperature": 0.3, "num_predict": 500},
    }).encode()
    req = urllib.request.Request(OLLAMA_URL + "/api/generate", data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode())
    return data.get("response", "").strip()


def advise_or_fallback(payload: dict, fallback_tips: list[str],
                       model: str | None = None) -> tuple[str, bool]:
    """(текст_советов, использована_ли_LLM)."""
    try:
        text = advise(payload, model=model)
        if text:
            return text, True
    except Exception:
        pass
    return "\n".join("• " + t for t in fallback_tips), False
