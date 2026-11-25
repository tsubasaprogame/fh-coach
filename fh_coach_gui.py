#!/usr/bin/env python3
"""FH Coach — графическая программа (tkinter).

Одно окно: подключение к игре (автоопределение FH5/FH6), живой дашборд,
сессионный анализ, база трасс (отпечатки), overlay-подсказки поверх игры.

Запуск:  python3 fh_coach_gui.py
"""
import json
import os
import queue
import socket
import threading
import time
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk

from games import PARSERS
from analyzer import split_laps, analyze_lap, consistency, theoretical_best, sector_times, complete_laps, is_warmup, detect_device
from coach import build_report
from carlib import get as car_get, register_stub, learn_power
from tracklib import TrackDB, HintEngine, path_length
from delta import build_reference, micro_sectors, top_losses
from ghostlib import save_ghost, match_ghost, ghost_reference
from profile import record_session, context as profile_context
from tracks_catalog import names as catalog_names, suggest as catalog_suggest, find as catalog_find, TYPE_NAMES
import agent as ai_agent

HERE = os.path.dirname(os.path.abspath(__file__))
KMH = 3.6
UI_FPS_MS = 50            # перерисовка дашборда (20 раз/сек, не чаще)
HINT_MS = 100             # обновление overlay-подсказок (10 раз/сек)
TIPS_MS = 4000            # переанализ сессии и определение трассы

# палитра overlay
OV_BG = "#010203"        # «прозрачный» цвет (transparentcolor)
OV_CARD = "#151a22"
OV_EDGE = "#2c3542"
OV_TEXT = "#e8edf4"
OV_DIM = "#8b95a5"
OV_ACCENT = "#00d2ff"
OV_RED = "#ff5252"
OV_YELLOW = "#ffd740"
OV_GREEN = "#69f0ae"


class LiveSession:
    """Приём телеметрии в фоновом потоке."""

    def __init__(self, port, game, on_frame, on_stop):
        self.port, self.game = port, game
        self.on_frame, self.on_stop = on_frame, on_stop
        self.frames = []
        self.running = False
        self.game_detected = None
        self.raw_packets = 0    # всего датаграмм по UDP (даже мусор)
        self.bad_packets = 0    # получили, но формат не распознан
        self._sock = None

    def start(self):
        self.running = True
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(("0.0.0.0", self.port))
        self._sock.settimeout(0.5)
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        auto = self.game == "auto"
        while self.running:
            try:
                buf, _ = self._sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                break
            self.raw_packets += 1
            frame = None
            for name in (["fh6", "fh5"] if auto else [self.game]):
                f = PARSERS[name](buf)
                if f:
                    if auto and self.game_detected is None:
                        self.game_detected = name
                    frame = f
                    break
            if frame is None:
                self.bad_packets += 1
                continue
            frame["t"] = time.time()
            self.frames.append(frame)
            try:
                self.on_frame(frame)
            except Exception:
                pass
        try:
            self._sock.close()
        except OSError:
            pass
        self.on_stop()

    def stop(self):
        self.running = False


def _round_rect(c, x1, y1, x2, y2, r, **kw):
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
           x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
           x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


class Overlay(tk.Toplevel):
    """Безрамочное полупрозрачное окно поверх игры (читает, не вводит — легально).
    Перетаскивается мышью, закрывается крестиком или Esc."""

    W, H = 360, 168

    def __init__(self, master):
        super().__init__(master)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        try:
            self.attributes("-alpha", 0.92)
        except tk.TclError:
            pass
        self.geometry("+%d+%d" % (self.winfo_screenwidth() - self.W - 40, 60))
        try:  # Windows: цвет фона становится прозрачным — «круглая» карточка
            self.configure(bg=OV_BG)
            self.attributes("-transparentcolor", OV_BG)
        except tk.TclError:
            self.configure(bg=OV_CARD)

        c = tk.Canvas(self, width=self.W, height=self.H, bd=0,
                      highlightthickness=0, bg=OV_BG)
        c.pack()
        self.c = c
        # карточка
        _round_rect(c, 4, 4, self.W - 4, self.H - 4, 18, fill=OV_CARD, outline=OV_EDGE)
        c.create_line(26, 10, self.W - 26, 10, fill=OV_ACCENT, width=2)
        # скорость + передача
        self.t_speed = c.create_text(28, 52, anchor="w", text="---",
                                     font=("Segoe UI", 34, "bold"), fill=OV_TEXT)
        c.create_text(30, 82, anchor="w", text="км/ч",
                      font=("Segoe UI", 9), fill=OV_DIM)
        self.gear_bg = _round_rect(c, self.W - 86, 30, self.W - 30, 84, 10,
                                   fill="#1f2733", outline=OV_EDGE)
        self.t_gear = c.create_text(self.W - 58, 57, text="–",
                                    font=("Segoe UI", 22, "bold"), fill=OV_ACCENT)
        # подсказка
        self.t_hint = c.create_text(self.W / 2, 116, text="жду данные…",
                                    font=("Segoe UI", 15, "bold"), fill=OV_TEXT,
                                    width=self.W - 50)
        # подвал: трасса + состояние референса
        self.t_foot = c.create_text(28, self.H - 18, anchor="w", text="",
                                    font=("Segoe UI", 9), fill=OV_DIM)
        # закрытие
        t_close = c.create_text(self.W - 22, 24, text="✕",
                                font=("Segoe UI", 11, "bold"), fill=OV_DIM)
        c.tag_bind(t_close, "<Button-1>", lambda e: self.destroy())
        c.tag_bind(t_close, "<Enter>", lambda e: c.itemconfigure(t_close, fill=OV_RED))
        c.tag_bind(t_close, "<Leave>", lambda e: c.itemconfigure(t_close, fill=OV_DIM))
        self.bind("<Escape>", lambda e: self.destroy())
        # перетаскивание
        self._drag = None
        c.bind("<Button-1>", self._drag_start)
        c.bind("<B1-Motion>", self._drag_move)

        self.hint_engine = None
        self.ref_lap = None
        self.track_name = None

    def _drag_start(self, e):
        self._drag = (e.x_root - self.winfo_x(), e.y_root - self.winfo_y())

    def _drag_move(self, e):
        if self._drag:
            self.geometry("+%d+%d" % (e.x_root - self._drag[0],
                                      e.y_root - self._drag[1]))

    def update_frame(self, f, hint):
        self.c.itemconfigure(self.t_speed, text=f"{f['speed_ms'] * KMH:.0f}")
        self.c.itemconfigure(self.t_gear, text=str(f["gear"]))
        if hint:
            if "ТОРМОЗИ" in hint:
                icon, color = "▼ ", OV_RED
            elif "МНОГО" in hint:
                icon, color = "⚠ ", OV_YELLOW
            elif "ГАЗ" in hint:
                icon, color = "▲ ", OV_GREEN
            else:
                icon, color = "", OV_TEXT
            self.c.itemconfigure(self.t_hint, text=icon + hint, fill=color)
        else:
            self.c.itemconfigure(self.t_hint, text="", fill=OV_TEXT)
        foot = self.track_name or ""
        if self.hint_engine is None:
            foot += ("  ·  " if foot else "") + "референс появится после полного круга"
        self.c.itemconfigure(self.t_foot, text=foot)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("FH Coach — тренер Forza Horizon 5/6")
        self.geometry("760x640")
        self.db = TrackDB()
        self.session = None
        self.overlay = None
        self.current_track = None
        self._last_hint = 0.0
        self._last_status = 0.0
        self._fq = queue.Queue()        # кадры из сетевого потока -> UI
        self._lap_start = {}            # кэш: номер круга -> dist в его начале
        self._ai_payload = None         # собранные данные для AI-советчика
        self._fallback_tips = []
        self._profile_recorded = False  # сессия уже записана в профиль
        self._ai_busy = False

        top = ttk.Frame(self); top.pack(fill="x", padx=10, pady=8)
        ttk.Label(top, text="Порт:").pack(side="left")
        self.e_port = ttk.Entry(top, width=7); self.e_port.insert(0, "20440"); self.e_port.pack(side="left", padx=4)
        ttk.Label(top, text="Игра:").pack(side="left", padx=(10, 0))
        self.c_game = ttk.Combobox(top, values=["auto", "fh5", "fh6"], width=6, state="readonly")
        self.c_game.set("auto"); self.c_game.pack(side="left", padx=4)
        self.b_start = ttk.Button(top, text="▶ Старт", command=self.toggle)
        self.b_start.pack(side="left", padx=10)
        self.b_overlay = ttk.Button(top, text="Overlay", command=self.toggle_overlay, state="disabled")
        self.b_overlay.pack(side="left")
        ttk.Label(top, text="Ввод:").pack(side="left", padx=(10, 0))
        self.c_device = ttk.Combobox(top, values=["авто", "клавиатура", "геймпад", "руль/геймпад"],
                                     width=11, state="readonly")
        self.c_device.set("авто"); self.c_device.pack(side="left", padx=4)
        ttk.Button(top, text="Диагностика", command=self.diagnostics).pack(side="left", padx=6)

        self.v_status = tk.Label(self, text="Включите Data Out в игре (FH6: не порты 5200–5300), затем 'Старт'.",
                                 fg="#555", anchor="w"); self.v_status.pack(fill="x", padx=12)

        dash = ttk.Frame(self); dash.pack(fill="x", padx=10, pady=6)
        self.v_dash = {}
        for key, label, unit in [("lap", "Круг", ""), ("top", "V макс", "км/ч"),
                                 ("last", "Последний круг", "с"), ("track", "Трасса", "")]:
            cell = ttk.Frame(dash); cell.pack(side="left", padx=14)
            ttk.Label(cell, text=label, font=("", 9)).pack()
            self.v_dash[key] = tk.Label(cell, text="—", font=("Consolas", 14, "bold"))
            self.v_dash[key].pack()

        mid = ttk.Frame(self); mid.pack(fill="both", expand=True, padx=10)
        ttk.Label(mid, text="Советы тренера (последний круг):", font=("", 10, "bold")).pack(anchor="w")
        self.txt_tips = tk.Text(mid, height=12, wrap="word", font=("Segoe UI", 10))
        self.txt_tips.pack(fill="both", expand=True, pady=4)

        bot = ttk.Frame(self); bot.pack(fill="x", padx=10, pady=6)
        ttk.Button(bot, text="Сохранить отчёт HTML", command=self.save_report).pack(side="left")
        ttk.Button(bot, text="Сохранить PDF", command=self.save_pdf).pack(side="left", padx=4)
        ttk.Button(bot, text="Назвать/запомнить трассу", command=self.name_track).pack(side="left", padx=8)
        ttk.Button(bot, text="Экспорт призрака", command=self.export_ghost).pack(side="left", padx=4)
        ttk.Button(bot, text="AI-совет", command=self.ai_advice).pack(side="left", padx=4)
        self.v_trackdb = tk.Label(bot, text=f"Трасс в базе: {len(self.db.tracks)}", fg="#555")
        self.v_trackdb.pack(side="right")

        # UI-циклы: опрос очереди кадров и периодический анализ
        self.after(UI_FPS_MS, self._poll_frames)
        self.after(TIPS_MS, self._periodic_refresh)

    def diagnostics(self):
        raw = self.session.raw_packets if self.session else 0
        bad = self.session.bad_packets if self.session else 0
        ok = len(self.session.frames) if self.session else 0
        if raw == 0:
            verdict = ("По UDP вообще ничего не приходит. Значит, игра не шлёт телеметрию "
                       "на этот компьютер/порт.\n\n"
                       "Чек-лист:\n"
                       "1. В игре: Настройки → HUD и геймплей → Data Out → ВКЛ.\n"
                       "2. Data IP: IP компьютера, где запущен Coach. Игра и Coach на одном ПК —\n"
                       "   укажите реальный IP сети (например 192.168.1.50), НЕ 127.0.0.1.\n"
                       "3. Data Port: тот же, что в Coach (по умолчанию 20440).\n"
                       "   ВАЖНО для FH6: не используйте порты 5200–5300!\n"
                       "4. Windows: разрешите python.exe в файрволе (или временно отключите).\n"
                       "5. Телеметрия шлётся ТОЛЬКО за рулём: в меню, паузе,\n"
                       "   повторах и на фото-режиме её нет. Нажмите «Старт» и ПОЕЗДИТЕ.\n"
                       "6. Узнайте свой IP: Win+R → cmd → ipconfig → IPv4-адрес.")
        elif ok == 0:
            verdict = (f"Пакеты приходят ({raw}), но ни один не распознан ({bad} мусорных).\n\n"
                       "Возможные причины:\n"
                       "1. В игре выбран НЕ 'Dash'-формат пакетов (нужен стандартный 324 байта).\n"
                       "2. Другой порт перехватывается сторонней программой (SimHub и т.п.).\n"
                       "   Закройте их или смените порт в обеих программах.\n"
                       "3. Игра консольная/Xbox — телеметрия консолей не доступна ПК-версии Coach.")
        else:
            verdict = (f"Всё работает: принято {ok} кадров (мусора: {bad}).\n"
                       "Если подсказок нет — проедьте хотя бы один полный круг,\n"
                       "подсказки overlay появляются со второго круга (нужен референс).")
        messagebox.showinfo("FH Coach — диагностика",
                            f"UDP-пакетов: {raw} · распознано: {ok} · отброшено: {bad}\n\n{verdict}")

    # ---------------- сессия ----------------

    def toggle(self):
        if self.session and self.session.running:
            self.session.stop()
            self.b_start.config(text="▶ Старт")
            return
        port = int(self.e_port.get() or 20440)
        game = self.c_game.get()
        # сетевой поток только кладёт кадры в очередь — tkinter трогаем лишь из главного
        self.session = LiveSession(port, game,
                                   on_frame=self._fq.put,
                                   on_stop=lambda: self.after(0, self.on_stop))
        self._lap_start.clear()
        self._profile_recorded = False
        try:
            self.session.start()
        except OSError as e:
            messagebox.showerror("FH Coach", f"Не удалось открыть UDP:{port}\n{e}")
            return
        self.b_start.config(text="■ Стоп")
        self.b_overlay.config(state="normal")
        self.v_status.config(text=f"Слушаю UDP:{port} ({game}). Поезжайте — данные появятся сами.")
        sess = self.session
        def check_silence():
            if sess.running and sess.raw_packets == 0:
                self.v_status.config(
                    text="За 10 секунд по UDP ничего не пришло. Проверьте Data Out в игре "
                         "(IP компьютера, порт) и нажмите «Диагностика».")
        self.after(10000, check_silence)

    def _poll_frames(self):
        """Раз в UI_FPS_MS забираем накопленные кадры и рисуем только последний."""
        latest = None
        try:
            while True:
                latest = self._fq.get_nowait()
        except queue.Empty:
            pass
        if latest is not None:
            self._render_frame(latest)
        self.after(UI_FPS_MS, self._poll_frames)

    def _render_frame(self, f):
        self.v_dash["lap"].config(text=str(f["lap"]))
        self.v_dash["top"].config(text=f"{f['speed_ms'] * KMH:.0f}")
        now = time.time()
        if self.session.game_detected and now - self._last_status > 1.0:
            self._last_status = now
            self.v_status.config(
                text=f"Игра определена: {self.session.game_detected.upper()} · "
                     f"кадров: {len(self.session.frames)}")
        elif not self.session.game_detected and self.session.raw_packets \
                and now - self._last_status > 2.0:
            self._last_status = now
            self.v_status.config(
                text=f"Пакеты по UDP приходят ({self.session.raw_packets}), но не распознаются. "
                     f"Похоже на другой формат/порт. Проверьте: Data Out в игре и кнопку «Диагностика».")
        # overlay-подсказки ~10 раз/сек
        if self.overlay and self.overlay.winfo_exists() and now - self._last_hint > HINT_MS / 1000:
            self._last_hint = now
            hint = None
            he = self.overlay.hint_engine
            if he and f.get("dist") is not None:
                lap = f["lap"]
                if lap not in self._lap_start:
                    self._lap_start[lap] = f["dist"]
                d_in_lap = (f["dist"] - self._lap_start[lap]) % 100000
                hint = he.hint(d_in_lap, f["speed_ms"], f["brake"] > 0.2,
                               f["accel"], lap_dist=getattr(he, "lap_dist", 1e9) or 1e9)
            self.overlay.update_frame(f, hint)

    def _device(self) -> str | None:
        """Выбранное устройство; 'авто' — определяем по телеметрии."""
        sel = self.c_device.get()
        if sel != "авто":
            return sel
        if self.session and self.session.frames:
            return detect_device(self.session.frames)
        return None

    def on_stop(self):
        self.v_status.config(text="Запись остановлена. Можно сохранить отчёт.")
        self.refresh_tips()
        # записываем сессию в профиль игрока (один раз на сессию)
        if not self._profile_recorded and getattr(self, "_last_analyses", None):
            try:
                record_session(self.current_track, self._last_analyses,
                               self._last_cons or {}, self._last_sectors)
                self._profile_recorded = True
            except Exception:
                pass

    # ---------------- призраки и AI ----------------

    def export_ghost(self):
        data = self._analyze()
        if not data or not data[0]:
            messagebox.showinfo("FH Coach", "Нет полных кругов для призрака.")
            return
        laps_frames, analyses, cons, best = data
        best_idx = min(range(len(analyses)), key=lambda i: analyses[i].time_s or 1e9)
        name = simpledialog.askstring(
            "FH Coach", "Имя призрака (тег игрока):",
            initialvalue=f"me_{self.current_track or 'track'}")
        if not name:
            return
        try:
            path = save_ghost(name, self.session.frames[-1].get("car"),
                              laps_frames[best_idx], self.current_track)
        except ValueError as e:
            messagebox.showerror("FH Coach", str(e))
            return
        messagebox.showinfo("FH Coach",
                            f"Призрак сохранён:\n{path}\n\nОтправь файл из папки ghosts другу — "
                            f"он положит его в свою папку ghosts, и Coach будет сравнивать его с тобой.")

    def ai_advice(self):
        if self._ai_busy:
            return
        if not self._ai_payload:
            messagebox.showinfo("FH Coach", "Нет данных для анализа — запишите минимум 2 круга.")
            return
        self._ai_busy = True
        self.txt_tips.insert("end", "\n🤖 AI-тренер думает…\n")
        payload, fallback = self._ai_payload, list(self._fallback_tips)

        def work():
            try:
                text, used = ai_agent.advise_or_fallback(payload, fallback)
            except Exception as e:
                text, used = f"(ошибка AI: {e})", False
            def show():
                self._ai_busy = False
                self.txt_tips.insert("end", "\n——— 🤖 AI-тренер ———\n")
                self.txt_tips.insert("end", text + "\n")
                if not used:
                    self.txt_tips.insert(
                        "end", "\n(Ollama не запущена — показаны шаблонные советы. "
                               "Установите Ollama и модель, например qwen2.5:7b, "
                               "для персональных советов.)\n")
                self.txt_tips.see("end")
            self.after(0, show)

        threading.Thread(target=work, daemon=True).start()

    # ---------------- анализ ----------------

    def _analyze(self):
        if not self.session or not self.session.frames:
            return None
        all_laps = complete_laps(split_laps(self.session.frames))
        laps_frames = [l for l in all_laps if not is_warmup(l)] or all_laps
        analyses = [analyze_lap(lf, lf[0]["lap"]) for lf in laps_frames]
        return laps_frames, analyses, consistency(analyses), theoretical_best(analyses)

    def _periodic_refresh(self):
        """Живой анализ и определение трассы — и без открытого overlay."""
        if self.session and self.session.frames:
            try:
                self.refresh_tips()
            except Exception:
                pass
        self.after(TIPS_MS, self._periodic_refresh)

    def refresh_tips(self):
        data = self._analyze()
        if not data:
            return
        laps_frames, analyses, cons, best = data
        # профиль машины: автозаводим заготовку, обновляем измеренные пики
        car_prof = None
        if self.session and self.session.frames:
            fr_car = self.session.frames[-1].get("car")
            if fr_car:
                car_prof = car_get(fr_car["ordinal"]) or register_stub(fr_car)
                pw = [f["power_w"] for f in self.session.frames if f.get("power_w", 0) > 0]
                tq = [f["torque_nm"] for f in self.session.frames if f.get("torque_nm", 0) > 0]
                if pw:
                    learn_power(fr_car["ordinal"], max(pw), max(tq) if tq else 0,
                                max(f["rpm_max"] for f in self.session.frames))
        tips = build_report(analyses, cons, best, car=car_prof,
                            device=self._device())["tips"] if analyses else ["Пока мало данных."]
        # определение трассы — пробуем все круги (первый может быть неполным)
        if laps_frames:
            name, conf = self.db.identify_any(laps_frames)
            self.current_track = name
            if name:
                self.v_dash["track"].config(text=f"{name} ({conf:.0%})")
            else:
                self.v_dash["track"].config(text="неизвестна")
                near, d = self.db.nearest(max(laps_frames, key=path_length))
                if near:
                    tips = [f"Трасса не опознана (ближайшая в базе: «{near}», "
                            f"совпадение {max(0, 1 - d / 0.05):.0%}). Если это она — "
                            f"переименуйте заново после чистого круга."] + tips
        if analyses:
            self.v_dash["last"].config(text=f"{analyses[-1].time_s:.1f}")
            self.v_dash["top"].config(text=f"{analyses[-1].top_speed_kmh:.0f}")
        # ---- дельта-анализ: последний круг против эталона (призрак или свой лучший) ----
        self._ai_payload = None
        sectors, losses, ghost_name = None, None, None
        if len(laps_frames) >= 2 and analyses:
            best_idx = min(range(len(analyses)), key=lambda i: analyses[i].time_s or 1e9)
            ref = build_reference(laps_frames[best_idx])
            # есть ли призрак для этой трассы — он важнее собственного круга
            ghost, gd = match_ghost(laps_frames[best_idx])
            if ghost:
                ref = ghost_reference(ghost)
                ghost_name = f"{ghost['name']} ({ghost.get('lap_time', '?')} с)"
            last = laps_frames[-1]
            try:
                sectors = micro_sectors(ref, last)
                losses = top_losses(sectors)
            except Exception:
                sectors, losses = None, None
            if losses:
                tips = [f"Δ к эталону ({ghost_name or 'свой лучший круг'}): "
                        f"{sectors[-1]['delta']:+.2f} с. Главные потери: " + "; ".join(
                            f"сектор {s['i']} −{s['lost']:.2f} с ({s['d_start']}–{s['d_end']} м, "
                            f"апекс {s['v_min']:.0f} vs {s['v_min_ref']:.0f} км/ч)"
                            for s in losses)] + tips
            # данные для AI-советчика
            fr = self.session.frames[-1]
            a = analyses[-1]
            style = {"brake_pct": round(a.brake_pct), "coast_pct": round(a.coast_pct),
                     "steering_roughness": round(a.steering_roughness, 2),
                     "locks": a.slip_lock_events, "spins": a.slip_spin_events}
            self._ai_payload = ai_agent.build_payload(
                self.current_track, fr.get("car"), cons, sectors, losses,
                style, profile_context(self.current_track), ghost_name,
                device=self._device())
        self._fallback_tips = tips
        self._last_sectors = sectors
        self._last_cons = cons
        self._last_analyses = analyses
        self.txt_tips.delete("1.0", "end")
        if cons:
            self.txt_tips.insert("end", f"Кругов: {cons['laps']} · лучший {cons['best']} с · "
                                        f"средний {cons['avg']} с · разброс {cons['spread']} с\n\n")
        for t in tips:
            self.txt_tips.insert("end", "• " + t + "\n\n")
        # референс для overlay — лучший круг (dist, speed)
        if self.overlay and self.overlay.winfo_exists() and laps_frames and analyses:
            best_idx = min(range(len(analyses)), key=lambda i: analyses[i].time_s or 1e9)
            bl = laps_frames[best_idx]
            d0 = bl[0]["dist"]
            ref = [[(x["dist"] - d0) % 1e9, x["speed_ms"]] for x in bl]
            self.overlay.hint_engine = HintEngine(ref)
            self.overlay.hint_engine.lap_dist = (bl[-1]["dist"] - d0)
            self.overlay.ref_lap = ref
            self.overlay.track_name = self.current_track

    def save_report(self):
        import report as report_mod
        data = self._analyze()
        if not data:
            messagebox.showinfo("FH Coach", "Нет данных — сначала запишите заезд.")
            return
        laps_frames, analyses, cons, best = data
        path = os.path.join(HERE, "session_live.jsonl")
        with open(path, "w") as f:
            for fr in self.session.frames:
                f.write(json.dumps(fr) + "\n")
        out = os.path.join(HERE, "report_live.html")
        report_mod.render(path, out)
        messagebox.showinfo("FH Coach", f"Отчёт сохранён:\n{out}")
        os.startfile(out) if hasattr(os, "startfile") else None

    def save_pdf(self):
        if not self.session or not self.session.frames:
            messagebox.showinfo("FH Coach", "Нет данных — сначала запишите заезд.")
            return
        import make_pdf
        path = os.path.join(HERE, "session_live.jsonl")
        with open(path, "w") as f:
            for fr in self.session.frames:
                f.write(json.dumps(fr) + "\n")
        out = os.path.join(HERE, "report_live.pdf")
        try:
            make_pdf.render_pdf(path, out, device=self._device())
        except Exception as e:
            messagebox.showerror("FH Coach", f"Не удалось собрать PDF:\n{e}")
            return
        messagebox.showinfo("FH Coach", f"PDF сохранён:\n{out}")
        os.startfile(out) if hasattr(os, "startfile") else None

    def name_track(self):
        data = self._analyze()
        if not data or not data[0]:
            messagebox.showinfo("FH Coach", "Нет полных кругов для отпечатка.")
            return
        lap = max(data[0], key=path_length)
        path_m = path_length(lap)
        name = self._ask_track_name(path_m)
        if not name:
            return
        # отпечаток по самому «длинному» кругу — он наиболее полный
        try:
            self.db.add(name, lap)
        except ValueError as e:
            messagebox.showerror("FH Coach", str(e))
            return
        self.current_track = name
        self.v_trackdb.config(text=f"Трасс в базе: {len(self.db.tracks)}")
        self.v_dash["track"].config(text=name)
        info = catalog_find(name)
        extra = ""
        if info:
            extra = (f"\n\nИз каталога FH6: {TYPE_NAMES.get(info[1], info[1])}, "
                     f"{info[2] or '?'} миль, кругов: {info[3]}.")
        messagebox.showinfo("FH Coach",
                            f"Трасса «{name}» запомнена — в следующий раз опознаю сам.{extra}")

    def _ask_track_name(self, path_m: float) -> str | None:
        """Диалог с каталогом трасс FH6: подсказки по длине следа, поиск."""
        dlg = tk.Toplevel(self)
        dlg.title("Назвать трассу")
        dlg.transient(self); dlg.grab_set()
        dlg.geometry("420x190")
        ttk.Label(dlg, text=f"Длина следа: {path_m:.0f} м — похожие трассы FH6 уже выбраны ниже.\n"
                            "Начните вводить название или выберите из каталога:",
                  wraplength=400).pack(padx=12, pady=(12, 4))
        sug = catalog_suggest(path_m)
        var = tk.StringVar(value=self.current_track or (sug[0] if sug else ""))
        cb = ttk.Combobox(dlg, textvariable=var, values=sug, width=50)
        cb.pack(padx=12, pady=4)

        def on_type(*_):
            q = var.get().lower()
            cb["values"] = [n for n in catalog_names() if q in n.lower()] or catalog_names()
        var.trace_add("write", on_type)

        row = ttk.Frame(dlg); row.pack(pady=10)
        result = {"name": None}
        def ok():
            result["name"] = var.get().strip()
            dlg.destroy()
        ttk.Button(row, text="Запомнить", command=ok).pack(side="left", padx=6)
        ttk.Button(row, text="Отмена", command=dlg.destroy).pack(side="left", padx=6)
        cb.bind("<Return>", lambda e: ok())
        cb.focus_set()
        self.wait_window(dlg)
        return result["name"]

    # ---------------- overlay ----------------

    def toggle_overlay(self):
        if self.overlay and self.overlay.winfo_exists():
            self.overlay.destroy(); self.overlay = None
            return
        self.overlay = Overlay(self)
        self.overlay.track_name = self.current_track
        self.refresh_tips()


if __name__ == "__main__":
    app = App()
    app.mainloop()
