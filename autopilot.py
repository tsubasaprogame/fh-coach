#!/usr/bin/env python3
"""FH Coach — автопилот: фоновый сбор и авто-отчёты без единой кнопки.

Запусти один раз перед игрой (или добавь в автозагрузку):

    python3 autopilot.py --port 20440

Что делает сам:
  1. Слушает UDP постоянно. Как только пошла телеметрия — начинает сессию.
  2. Тишина IDLE_STOP секунд (меню, выход из гонки) — сессия закрывается.
  3. Если в сессии есть 2+ полных боевых круга — автоматически:
     - сохраняет лог в sessions/,
     - опознаёт трассу по базе (неизвестную предлагает из каталога FH6),
     - сравнивает с призраком (свой или чужой), считает дельту по секторам,
     - обновляет профиль игрока и призрак, если побит рекорд,
     - собирает HTML-отчёт в reports/ и открывает его,
     - пишет AI-совет (если доступна Ollama) в тот же отчёт и консоль.
  4. Возвращается к прослушке — можно играть дальше, всё повторится.

Ctrl+C — выход.
"""
import argparse
import json
import os
import re
import socket
import threading
import time

from games import PARSERS
from analyzer import (split_laps, complete_laps, is_warmup, analyze_lap,
                      consistency, theoretical_best, detect_device)
from coach import build_report
from tracklib import TrackDB, path_length
from delta import build_reference, micro_sectors, top_losses
from ghostlib import match_ghost, ghost_reference, save_ghost
from profile import record_session, context as profile_context
from carlib import get as car_get, register_stub, learn_power, display_name
from tracks_catalog import suggest as catalog_suggest
import agent as ai_agent

HERE = os.path.dirname(os.path.abspath(__file__))
IDLE_STOP = 25.0          # тишина = конец сессии
MIN_LAPS = 2
LOCK_PATH = os.path.join(HERE, ".autopilot.lock")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ProcessLookupError):
        return False


def _single_instance() -> bool:
    """Lock-файл с PID: второй автопилот не стартует (защита от дублей)."""
    import atexit
    if os.path.exists(LOCK_PATH):
        try:
            old = int(open(LOCK_PATH).read().strip())
            if old != os.getpid() and _pid_alive(old):
                return False
        except (ValueError, OSError):
            pass
    with open(LOCK_PATH, "w") as f:
        f.write(str(os.getpid()))
    atexit.register(lambda: os.path.exists(LOCK_PATH) and os.remove(LOCK_PATH))
    return True


class Autopilot:
    def __init__(self, port, game="auto", want_pdf=False, want_ai=True):
        self.port, self.game = port, game
        self.want_pdf, self.want_ai = want_pdf, want_ai
        self.db = TrackDB()
        self.frames = []
        self.last_pkt = None
        self.game_detected = None
        self.session_no = 0
        self._proc_lock = threading.Lock()
        # ручная метка режима: онлайн/райвалс по телеметрии не различить
        self.mode_tag = None  # None = авто (гонка/свободная езда)
        # авто-завершение по паузе: гоночные часы замерли — гонка кончилась
        self._rt_last = None
        self._rt_at = time.time()
    PAUSE_STOP = 60.0     # секунд паузы = конец сессии

    _MODE_KEYS = {b"o": "онлайн", b"r": "райвалс", b"f": "свободная езда", b"a": None}

    def _keyboard_loop(self):
        """Фоновые клавиши-метки режима: o — онлайн, r — райвалс,
        f — свободная езда, a — авто. Действует на следующую сессию."""
        try:
            import msvcrt
        except ImportError:
            return
        while True:
            try:
                ch = msvcrt.getch().lower()
            except Exception:
                return
            if ch in self._MODE_KEYS:
                self.mode_tag = self._MODE_KEYS[ch]
                print(f"[autopilot] режим: {self.mode_tag or 'авто'}")

    def run(self):
        if not _single_instance():
            print("[autopilot] уже запущен — второй экземпляр не нужен. Выход.")
            return
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("0.0.0.0", self.port))
        sock.settimeout(1.0)
        # ретрансляция на port+1 — чтобы живой оверлей (overlay.py) тоже получал данные
        relay = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        relay_addr = ("127.0.0.1", self.port + 1)
        print(f"[autopilot] слушаю UDP:{self.port}. Играй — отчёты будут сами. Ctrl+C — выход.")
        print("[autopilot] метки режима: o — онлайн, r — райвалс, f — свободная езда, a — авто.")
        threading.Thread(target=self._keyboard_loop, daemon=True).start()
        try:
            while True:
                try:
                    buf, _ = sock.recvfrom(1024)
                except socket.timeout:
                    buf = None
                now = time.time()
                if buf is not None:
                    try:
                        relay.sendto(buf, relay_addr)
                    except OSError:
                        pass
                    frame = None
                    for name in (["fh6", "fh5"] if self.game == "auto" else [self.game]):
                        f = PARSERS[name](buf)
                        if f:
                            frame = f
                            if self.game_detected is None:
                                self.game_detected = name
                                print(f"[autopilot] игра определена: {name.upper()}")
                            break
                    if frame:
                        frame["t"] = now
                        if not self.frames:
                            print("[autopilot] пошла телеметрия — записываю сессию…")
                        self.frames.append(frame)
                        self.last_pkt = now
                        rt = frame.get("race_time")
                        if rt is not None and rt != self._rt_last:
                            self._rt_last = rt
                            self._rt_at = now
                # конец сессии по тишине
                if self.frames and self.last_pkt and now - self.last_pkt > IDLE_STOP:
                    self._finish_session()
                # конец сессии по долгой паузе: кадры идут, часы стоят
                elif self.frames and self._rt_last is not None \
                        and now - self._rt_at > self.PAUSE_STOP:
                    print("[autopilot] пауза больше минуты — завершаю сессию.")
                    self._finish_session()
                    self._rt_last = None
        except KeyboardInterrupt:
            print("\n[autopilot] остановка…")
            if self.frames:
                self._finish_session()
        finally:
            sock.close()

    # ---------------- спринты A→B ----------------

    def _try_sprint(self, frames) -> bool:
        """Если сессия — спринт A→B: учим маршрут, сравниваем с лучшим,
        собираем отчёт. Возвращает True, если спринт распознан."""
        from analyzer import split_events
        import routelib
        import report as report_mod
        # самый длинный заезд сессии (по пути) — кандидат в спринт
        events = split_events(frames)
        cand = max(events, key=routelib.path_length, default=[])
        if not routelib.is_sprint(cand):
            return False
        key = routelib.route_key(cand[0]["pos"])
        route, is_record = routelib.record_run(key, cand, car=cand[-1].get("car"))
        dist = routelib.path_length(cand)
        t = (cand[-1]["ts_ms"] - cand[0]["ts_ms"]) / 1000
        print(f"[autopilot] СПРИНТ: {route['name']} — {dist:.0f} м за {t:.3f} с, "
              f"проезд №{route['runs']}" + (" — РЕКОРД!" if is_record else
              f", лучший {route['best_time']} с"))
        ts = time.strftime("%Y%m%d_%H%M%S")
        os.makedirs(os.path.join(HERE, "reports"), exist_ok=True)
        out_html = os.path.join(HERE, "reports", f"sprint_{ts}.html")
        device = detect_device(cand)
        mode = self.mode_tag or "спринт"
        report_mod.render_sprint(cand, route, is_record, out_html,
                                 device=device, mode=mode)
        print(f"[autopilot] отчёт: {out_html}")
        if hasattr(os, "startfile"):
            os.startfile(out_html)
        return True

    # ---------------- обработка завершённой сессии ----------------

    def _finish_session(self):
        frames, self.frames = self.frames, []
        self.session_no += 1
        # обработка (отчёт + AI-советы) может занимать минуты — уводим в фон,
        # иначе цикл приёма стоит и телеметрия следующего заезда теряется
        threading.Thread(target=self._process_worker,
                         args=(frames,), daemon=True).start()

    def _process_worker(self, frames):
        with self._proc_lock:   # обработки идут по очереди, приём — параллельно
            print(f"[autopilot] разбираю сессию в фоне ({len(frames)} кадров)…")
            try:
                self._process(frames)
            except Exception as e:
                print(f"[autopilot] ошибка обработки: {e}")
            print("[autopilot] сессия разобрана.")

    def _process(self, frames, log_path=None):
        # ревайнды отменяют кадры — чистим до любого анализа
        from analyzer import clean_rewinds
        frames = clean_rewinds(frames)
        all_laps = complete_laps(split_laps(frames))
        laps = [l for l in all_laps if not is_warmup(l)]

        ts = time.strftime("%Y%m%d_%H%M%S")
        os.makedirs(os.path.join(HERE, "sessions"), exist_ok=True)
        os.makedirs(os.path.join(HERE, "reports"), exist_ok=True)
        if log_path is None:
            log_path = os.path.join(HERE, "sessions", f"session_{ts}.jsonl")
            with open(log_path, "w") as f:
                for fr in frames:
                    f.write(json.dumps(fr) + "\n")

        if len(laps) < MIN_LAPS:
            # может, это спринт A→B?
            if self._try_sprint(frames):
                return
            # не гонка (свободная езда, драг, пробный заезд) — лог УЖЕ сохранён,
            # пишем короткую сводку, чтобы заезд не терялся
            from analyzer import conditions
            car = frames[-1].get("car") or {}
            vmax = max(f["speed_ms"] for f in frames) * 3.6
            dist = path_length(frames)
            cond = conditions(frames)
            print(f"[autopilot] полных кругов нет — свободный заезд: "
                  f"{display_name(car)}, {dist:.0f} м, макс {vmax:.0f} км/ч, "
                  f"ввод: {detect_device(frames)}, {cond['tag']}. "
                  f"Лог сохранён: {log_path}")
            return

        analyses = [analyze_lap(l, l[0]["lap"]) for l in laps]
        cons = consistency(analyses)
        best = theoretical_best(analyses)
        device = detect_device([f for l in laps for f in l])

        # машина
        car = frames[-1].get("car") or {}
        prof_car = car_get(car.get("ordinal")) or register_stub(car)
        pw = [f["power_w"] for f in frames if f.get("power_w", 0) > 0]
        if pw:
            learn_power(car["ordinal"], max(pw), 0,
                        max(f["rpm_max"] for f in frames))

        # трасса
        track_name, conf = self.db.identify_any(laps)
        suggestion = None
        if not track_name:
            best_lap_path = max(path_length(l) for l in laps)
            sug = catalog_suggest(best_lap_path, 3)
            suggestion = sug[0] if sug else None
            print(f"[autopilot] трасса неизвестна. Похоже на: {', '.join(sug)} — "
                  f"подтверди через GUI («Назвать трассу»).")
        else:
            print(f"[autopilot] трасса: {track_name} ({conf:.0%})")

        # чистота кругов (райвалс-правила): удар или съезд — грязный;
        # обрезанный в начале круг (время занижено) — вне рекордов
        from analyzer import is_dirty, is_truncated
        for i, l in enumerate(laps):
            if is_truncated(l):
                print(f"[autopilot] круг {analyses[i].lap_no} обрезан в начале "
                      f"({analyses[i].time_s:.3f} с) — в рекорды не берём")
        whole = [i for i, l in enumerate(laps) if not is_truncated(l)] \
            or list(range(len(laps)))
        fastest = min(whole, key=lambda i: analyses[i].time_s or 1e9)
        ref_frames = laps[fastest]
        dirty = [is_dirty(l, ref_frames) for l in laps]
        for i, d in enumerate(dirty):
            if d["dirty"]:
                print(f"[autopilot] круг {analyses[i].lap_no} — ГРЯЗНЫЙ ({d['reason']})")
        clean = [i for i in whole if not dirty[i]["dirty"]]
        pool = clean or whole

        # условия заезда: сезон/покрытие (температура шин, пробуксовка
        # относительно нормы ЭТОЙ машины)
        from analyzer import conditions
        from carlib import learn_conditions
        base_slip = (prof_car.get("cond_baseline") or {}).get("slip_pct")
        cond = conditions([f for l in laps for f in l], baseline_slip=base_slip)
        print(f"[autopilot] условия: {cond['tag']} "
              f"(шины {cond['tire_avg_c']}°C, пробуксовка {cond['slip_pct']}%"
              f"{f', норма машины {base_slip}%' if base_slip else ''})")
        learn_conditions(car["ordinal"], cond["slip_pct"])

        # идеальные точки переключения — доучиваем по мере накопления данных
        try:
            import shiftlib
            shiftlib.learn(car["ordinal"])
        except Exception:
            pass

        # призрак и дельта — по лучшему ЧИСТОМУ ПОЛНОМУ кругу;
        # эталон — быстрейший на ТОЙ ЖЕ машине, иначе абсолютный (с пометкой)
        best_idx = min(pool, key=lambda i: analyses[i].time_s or 1e9)
        best_lap = laps[best_idx]
        ghost_same, _ = match_ghost(best_lap, car_ordinal=car.get("ordinal"),
                                    car_pi=car.get("pi"), same_car_only=True)
        ghost_abs, _ = match_ghost(best_lap)
        ghost = ghost_same or ghost_abs
        if ghost_same is None and ghost_abs is not None:
            print(f"[autopilot] своего призрака на {display_name(car)} нет — "
                  f"дельта к абсолютному эталону ({ghost_abs['name']}, другая машина).")
        ref = ghost_reference(ghost) if ghost else build_reference(best_lap)
        sectors = micro_sectors(ref, best_lap)
        losses = top_losses(sectors)
        # главная подсказка для оверлея: ОДНА мысль на следующий заезд —
        # худший участок и что там делать по эталону
        try:
            tip = None
            if losses:
                w = losses[0]
                dv = w["v_min_ref"] - w["v_min"]
                where = f"участок {w['d_start']:.0f}–{w['d_end']:.0f} м"
                if 3 < dv < 60:
                    tip = (f"{where}: эталон держит минимум на {dv:.0f} км/ч "
                           f"быстрее — позже тормози / раньше открывайся "
                           f"(−{w['lost']:.2f} с)")
                else:
                    tip = f"{where}: теряешь {w['lost']:.2f} с — главный резерв круга"
            elif sectors[-1]["delta"] < 0:
                tip = "темп лучше эталона — держи то же торможение и апексы"
            if tip:
                with open(os.path.join(HERE, "overlay_tip.json"), "w",
                          encoding="utf-8") as fh:
                    json.dump({"text": tip, "track": track_name,
                               "ts": time.time()}, fh, ensure_ascii=False)
                print(f"[autopilot] подсказка в оверлей: {tip}")
        except Exception:
            pass
        # конкретные подсказки из сравнения с эталоном
        try:
            from coachtips import reference_tips
            for t in reference_tips(best_lap if ghost else laps[-1], ref, sectors):
                print(f"[autopilot] совет: {t}")
        except Exception:
            pass
        ghost_name = f"{ghost['name']} ({ghost['lap_time']} с)" if ghost else None
        delta_total = sectors[-1]["delta"]

        # новый рекорд НА ЭТОЙ МАШИНЕ -> её призрак (только чистым кругом!)
        car_slug = re.sub(r"[^\w]+", "_", display_name(car))[:24]
        if car.get("pi"):
            car_slug += f"_PI{car['pi']}"
        if ghost_same or ghost_abs:
            print(f"[autopilot] рекорд на этой машине: "
                  f"{ghost_same['lap_time'] if ghost_same else '—'} / "
                  f"абсолютный: {ghost_abs['lap_time'] if ghost_abs else '—'}")
        if dirty[best_idx]["dirty"]:
            print(f"[autopilot] лучший круг {analyses[best_idx].time_s:.3f} с грязный "
                  f"({dirty[best_idx]['reason']}) — призрак НЕ обновляю, как в райвалс.")
        elif ghost_same and analyses[best_idx].time_s < ghost_same["lap_time"]:
            save_ghost(ghost_same["name"], car, best_lap, track_name,
                       lap_time_s=analyses[best_idx].time_s, conditions=cond)
            print(f"[autopilot] РЕКОРД НА МАШИНЕ! {analyses[best_idx].time_s:.3f} с — "
                  f"призрак обновлён.")
            try:  # фанфары
                import winsound
                winsound.Beep(880, 150)
                winsound.Beep(1174, 250)
            except Exception:
                pass
        elif not ghost_same and track_name:
            save_ghost(f"me_{track_name}_{car_slug}", car, best_lap, track_name,
                       lap_time_s=analyses[best_idx].time_s, conditions=cond)
            print(f"[autopilot] создан первый призрак для трассы на {display_name(car)}.")

        # профиль
        record_session(track_name, analyses, cons, sectors)

        # сетап: передаточные и изменения с прошлой сессии на этой машине
        import tunelib
        tune = tunelib.compare_and_save(car, [f for l in laps for f in l])
        mode = self.mode_tag or tunelib.session_mode(laps)
        tag_note = " (метка вручную)" if self.mode_tag else ""
        print(f"[autopilot] режим: {mode}{tag_note}; машина: {display_name(car)}")
        gears = tune["snap"]["gears"]
        if gears:
            print(f"[autopilot] коробка: " + ", ".join(f"{g}-я {v:.2f}" for g, v in gears.items()))
        for ch in tune["changes"]:
            print(f"[autopilot] ИЗМЕНЕНИЕ СЕТАПА: {ch}")

        # отчёт
        import report as report_mod
        out_html = os.path.join(HERE, "reports", f"report_{ts}.html")
        report_mod.render(log_path, out_html, device=device, mode=mode)
        print(f"[autopilot] кругов: {cons.get('laps')}, лучший {cons.get('best')} с, "
              f"разброс {cons.get('spread')} с, Δ к эталону {delta_total:+.3f} с")
        try:  # потенциальное время: сборка лучших микросекторов всех чистых кругов
            from delta import potential_time
            clean_laps = [laps[i] for i in pool
                          if not dirty[i]["dirty"]] if any(
                              not dirty[i]["dirty"] for i in pool) else [laps[i] for i in pool]
            pot = potential_time(clean_laps)
            if pot and cons.get("best"):
                print(f"[autopilot] 💎 потенциальное время: {pot['time']:.3f} с "
                      f"(−{cons['best'] - pot['time']:.3f} с к лучшему)")
        except Exception:
            pass
        print(f"[autopilot] отчёт: {out_html}")
        try:  # лидерборд машины × трассы
            import leaderboard
            leaderboard.render()
        except Exception as e:
            print(f"[autopilot] лидерборд не обновлён: {e}")

        if self.want_pdf:
            import make_pdf
            out_pdf = os.path.join(HERE, "reports", f"report_{ts}.pdf")
            make_pdf.render_pdf(log_path, out_pdf, device=device)
            print(f"[autopilot] PDF: {out_pdf}")

        # AI-совет (в фоне, чтобы не блокировать запись)
        if self.want_ai:
            last = analyses[-1]
            style = {"brake_pct": round(last.brake_pct), "coast_pct": round(last.coast_pct),
                     "steering_roughness": round(last.steering_roughness, 2),
                     "locks": last.slip_lock_events, "spins": last.slip_spin_events}
            car2 = dict(car); car2["имя"] = display_name(car)
            if prof_car.get("engine_note"):
                car2["мотор"] = prof_car["engine_note"]
            payload = ai_agent.build_payload(
                track_name or suggestion, car2, cons, sectors, losses, style,
                profile_context(track_name), ghost_name, device=device)
            payload["режим"] = mode
            fallback = build_report(analyses, cons, best, car=prof_car, device=device)["tips"]

            def ai_job():
                text, used = ai_agent.advise_or_fallback(payload, fallback)
                tag = "AI-тренер" if used else "тренер (шаблон)"
                print(f"\n——— {tag} по сессии {ts} ———\n{text}\n")
                with open(os.path.join(HERE, "reports", f"advice_{ts}.txt"), "w",
                          encoding="utf-8") as f:
                    f.write(text + "\n")
            threading.Thread(target=ai_job, daemon=True).start()

        if hasattr(os, "startfile"):
            os.startfile(out_html)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=20440)
    ap.add_argument("--game", choices=list(PARSERS), default="auto")
    ap.add_argument("--pdf", action="store_true", help="дополнительно собирать PDF")
    ap.add_argument("--no-ai", action="store_true", help="не вызывать AI-тренера")
    ap.add_argument("--reprocess", metavar="LOG", default=None,
                    help="переобработать готовый лог sessions/*.jsonl и выйти")
    a = ap.parse_args()
    if a.reprocess:
        from analyzer import load_log
        ap_obj = Autopilot(a.port, a.game, a.pdf, not a.no_ai)
        ap_obj._process(load_log(a.reprocess), log_path=a.reprocess)
        time.sleep(1)  # дать AI-потоку дописать
    else:
        Autopilot(a.port, a.game, a.pdf, not a.no_ai).run()
