#!/usr/bin/env python3
"""FH Coach — живой оверлей-дельта поверх игры.

    python3 overlay.py --port 20440

Прозрачное окно без фона: только крупная живая дельта к призраку —
зелёная «−0.214» (быстрее эталона) или красная «+0.387» (медленнее).
Спидометр не дублируем — он есть в игре. Призрак опознаётся автоматически
после первого круга; можно задать явно: --ghost файл.json.

Горячие клавиши (работают даже когда игра в фокусе):
    F9  — клик-сквозь вкл/выкл (клики проходят в игру)
    F10 — спрятать/показать
    Перетаскивание — мышью за цифры (когда клик-сквозь выключен).
"""
import argparse
import ctypes
import json
import math
import os
import socket
import threading
import time
import tkinter as tk

import routelib
import carlib
from games import PARSERS
from delta import time_at
from ghostlib import match_ghost, ghost_reference
from analyzer import clean_rewinds
from carlib import CLASSES

CHROMA = "#010101"        # цвет-«прозрачность» (transparentcolor)
FG = "#f2f4f8"
DIM = "#9aa1ad"
GREEN = "#2ee06c"
RED = "#ff4757"

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x80000
WS_EX_TRANSPARENT = 0x20
VK_F9, VK_F10 = 0x78, 0x79


class Telemetry:
    """UDP-приём в фоне: последний кадр + накопленные круги для призрака."""

    def __init__(self, port, game="auto"):
        self.port, self.game = port, game
        self.frame = None
        self.frames_all = []
        self.lap_start = None       # (dist, ts_ms, race_time) начала круга
        self.lap_no = None
        self.ghost_ref = None
        self.ghost_name = None
        self.track_name = None
        self.ghost_tried = False
        self._match_lap = None      # круг, на котором уже пробовали опознать
        self.sector_deltas = []     # дельта на конце каждого пройденного сектора
        self.last_lap = None        # {time, at, car_class} последнего круга
        self._rt_last = None        # последние гоночные часы
        self._rt_at = time.time()   # когда часы последний раз менялись
        self._last_raw = None       # последний «сырой» счётчик дистанции
        self._frozen_n = 0          # кадров подряд без движения счётчика
        self._gps_acc = 0.0         # накопленный GPS-путь
        self._gps_base = None       # база GPS-режима (None — счётчик живой)
        self._last_pos = None
        self._pt_i = 0              # индекс ближайшей точки маршрута
        self.lock = threading.Lock()
        self.running = True

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        bound = False
        for p in (self.port, self.port + 1):
            try:
                sock.bind(("0.0.0.0", p))
                bound = True
                break
            except OSError:
                continue   # порт занят (автопилот?) — он ретранслирует на port+1
        if not bound:
            return
        sock.settimeout(0.5)
        parsers = ["fh6", "fh5"] if self.game == "auto" else [self.game]
        while self.running:
            try:
                buf, _ = sock.recvfrom(1024)
            except socket.timeout:
                continue
            frame = None
            for name in parsers:
                f = PARSERS[name](buf)
                if f:
                    frame = f
                    break
            if not frame:
                continue
            frame["t"] = time.time()
            # в части режимов FH6 счётчик дистанции заморожен — живое
            # расстояние считаем по GPS, иначе сектора и дельта мертвы
            raw = frame.get("dist")
            pos = frame.get("pos")
            if pos and self._last_pos:
                step = math.hypot(pos[0] - self._last_pos[0],
                                  pos[2] - self._last_pos[2])
                if step < 100:            # телепорты не считаем
                    self._gps_acc += step
            if raw is not None and self._last_raw is not None \
                    and abs(raw - self._last_raw) > 0.01:
                self._frozen_n = 0
                self._gps_base = None
            else:
                self._frozen_n += 1
                if self._frozen_n == 30 and self._gps_base is None:
                    self._gps_base = self._gps_acc - (raw or 0.0)
            if self._gps_base is not None:
                frame["dist"] = self._gps_acc - self._gps_base
            self._last_raw = raw
            if pos:
                self._last_pos = pos
            with self.lock:
                self.frame = frame
                self.frames_all.append(frame)
                if len(self.frames_all) > 120000:
                    self.frames_all = self.frames_all[-60000:]
                if frame["lap"] != self.lap_no:
                    # круг закончился — фиксируем его время по гоночным часам
                    if self.lap_start is not None and \
                            self.lap_start[2] is not None and \
                            frame.get("race_time") is not None:
                        lt = frame["race_time"] - self.lap_start[2]
                        if 10.0 < lt < 600.0:
                            self.last_lap = {"time": lt, "at": time.time(),
                                             "car_class": (frame.get("car") or {})
                                             .get("class")}
                    self.lap_no = frame["lap"]
                    self.lap_start = (frame["dist"], frame["ts_ms"],
                                      frame.get("race_time"))
                    self.sector_deltas = []
                    self._pt_i = 0
                rt = frame.get("race_time")
                if rt is not None and rt != self._rt_last:
                    self._rt_last = rt
                    self._rt_at = time.time()
        sock.close()

    def paused(self) -> bool:
        """Игра на паузе: кадры идут, но гоночные часы замерли."""
        with self.lock:
            f = self.frame
        if not f or f.get("race_time") is None:
            return False
        return time.time() - f["t"] < 2.0 and time.time() - self._rt_at > 1.0

    def _elapsed(self, f, ls) -> float:
        """Время от начала круга: по гоночным часам (на паузе замирают),
        фолбэк — по метке кадра."""
        if f.get("race_time") is not None and ls[2] is not None:
            return f["race_time"] - ls[2]
        return (f["ts_ms"] - ls[1]) / 1000.0

    def _live_dist(self, f, ref, ls) -> float:
        """Дистанция прогресса по эталону. Если у маршрута есть точки —
        привязываемся к ближайшей координате (устойчиво к ревайндам:
        откатил — вернулся на ту же точку трассы). Иначе — по счётчику."""
        pts = ref.get("pts")
        pos = f.get("pos")
        if pts and pos:
            best_i, best_d2 = self._pt_i, None
            n = len(pts)
            lo = max(0, self._pt_i - 40)
            hi = min(n, self._pt_i + 40)
            for i in range(lo, hi):
                dx = pts[i][1] - pos[0]
                dz = pts[i][2] - pos[2]
                d2 = dx * dx + dz * dz
                if best_d2 is None or d2 < best_d2:
                    best_d2, best_i = d2, i
            if best_d2 is not None and best_d2 < 30 * 30:   # на трассе
                self._pt_i = best_i
                return pts[best_i][0]
            # далеко от линии маршрута — позицию не трогаем (съезд/срезка)
        return f["dist"] - ls[0]

    def live_delta(self):
        """Дельта к призраку по текущей дистанции круга. None — нет данных."""
        with self.lock:
            f, ref, ls = self.frame, self.ghost_ref, self.lap_start
        if not f or not ref or not ls:
            return None
        d = self._live_dist(f, ref, ls)
        t = self._elapsed(f, ls)
        if d < 5 or d > ref["lap_dist"]:
            return None
        return t - time_at(ref, d)

    def sector_state(self, n_sectors: int = 10):
        """(текущий_сектор, дельты_на_концах_секторов).
        Дельта внутри сектора = разница соседних записей."""
        with self.lock:
            f, ref, ls = self.frame, self.ghost_ref, self.lap_start
        if not f or not ref or not ls:
            return None, []
        d = self._live_dist(f, ref, ls)
        if d < 5 or d > ref["lap_dist"]:
            return None, list(self.sector_deltas)
        delta = self.live_delta()
        if delta is None:
            return None, list(self.sector_deltas)
        step = ref["lap_dist"] / n_sectors
        k = min(n_sectors - 1, int(d / step))
        # зафиксировать дельту на концах уже пройденных секторов
        sd = list(self.sector_deltas)
        while len(sd) < k:
            sd.append(delta)   # сектор уже позади — дельта актуальная
        self.sector_deltas = sd
        return k, sd

    def maybe_match_ghost(self, ghost_file=None):
        """Опознаём призрака по последнему полному кругу. Если не вышло
        (круг обрезан, трасса новая) — пробуем снова на следующем круге."""
        if self.ghost_ref is not None:
            return
        with self.lock:
            frames = list(self.frames_all)
            lap_no = self.lap_no
        if ghost_file:
            try:
                with open(ghost_file, encoding="utf-8") as fh:
                    g = json.load(fh)
                self.ghost_ref = ghost_reference(g)
                self.ghost_name = g.get("name", "призрак")
                self.track_name = g.get("track_name")
            except (OSError, json.JSONDecodeError, KeyError):
                pass
            self.ghost_tried = True
            return
        cur = [f for f in clean_rewinds(frames) if f["lap"] == (lap_no - 1 if lap_no else 0)]
        if len(cur) < 400:
            return
        # одна попытка на круг: не дёргаем матчер на каждом тике
        if cur and cur[0].get("lap") == self._match_lap:
            return
        self._match_lap = cur[0].get("lap") if cur else None
        g, dist = match_ghost(cur)
        if g:
            ref = ghost_reference(g)
            span = routelib.path_length(cur)
            # спринт длиннее кольцевого круга — призрак не тот, не берём
            if span > ref["lap_dist"] * 1.3:
                g = None
            else:
                self.ghost_ref = ref
                self.ghost_name = f"{g['name']} ({g['lap_time']} с)"
                self.track_name = g.get("track_name")
        if not g:
            self._try_route(cur)
        self.ghost_tried = True   # для подписи: хотя бы одна попытка была

    def _try_route(self, cur) -> bool:
        """Спринт A→B: референс — лучший проезд этого маршрута из routelib."""
        if not cur or not cur[0].get("pos"):
            return False
        route = routelib.match(routelib.route_key(cur[0]["pos"]))
        if not route or not route.get("ref"):
            return False
        self.ghost_ref = routelib.route_reference(route)
        self._pt_i = 0
        self.ghost_name = (f"{route.get('name', 'спринт')} "
                           f"({route.get('best_time')} с)")
        self.track_name = route.get("name")
        return True

    def maybe_rescue_sprint(self):
        """Самолечение: призрак опознался как кольцо, а заезд растёт дальше
        его длины — значит это спринт. Сбрасываем и ищем маршрут."""
        with self.lock:
            f, ref, ls = self.frame, self.ghost_ref, self.lap_start
            frames = list(self.frames_all)
        if not f or not ref or not ls:
            return
        d = f["dist"] - ls[0]
        if d <= ref["lap_dist"] * 1.1:
            return
        cur = [fr for fr in clean_rewinds(frames) if fr["lap"] == f["lap"]]
        ok = self._try_route(cur)
        # спринт без записанного маршрута: честный «нет призрака» вместо
        # секторов по чужому короткому кругу
        self.ghost_ref = self.ghost_ref if ok else None
        self.sector_deltas = []
        self.ghost_tried = True


class Overlay:
    W, H = 300, 142
    N_SECTORS = 10
    RECORDS = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "records.json")

    def __init__(self, port, game, ghost_file):
        self.tel = Telemetry(port, game)
        self.tel.start()
        self.ghost_file = ghost_file
        self.click_through = False
        self.visible = True
        self._hidden_auto = False     # авто-скрытие вне Forza
        self._f9_was = self._f10_was = False
        self._records = {}            # трасса -> класс -> рекорд (leaderboard)
        self._records_mtime = 0.0
        self._sector_shown = (0, 0.0, 0.0)   # (№, ±, когда) для F1-подписи

        self.root = tk.Tk()
        self.root.title("FH Coach")
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.95)
        # полностью прозрачный фон: рисуем только текст
        self.root.attributes("-transparentcolor", CHROMA)
        self.root.overrideredirect(True)
        sw = self.root.winfo_screenwidth()
        self.root.geometry(f"{self.W}x{self.H}+{int(sw / 2 - self.W / 2)}+8")
        self.cv = tk.Canvas(self.root, width=self.W, height=self.H,
                            bg=CHROMA, highlightthickness=0, bd=0)
        self.cv.pack()
        self.cv.bind("<Button-1>", self._drag_start)
        self.cv.bind("<B1-Motion>", self._drag)
        self.root.bind("<Escape>", lambda e: self.root.destroy())
        self._dx = self._dy = 0
        self._user32 = ctypes.windll.user32 if hasattr(ctypes, "windll") else None
        self.root.after(500, self._apply_exstyle)

        # shift-light: три огня над тахометром, как в F1
        self.dot = tk.Toplevel(self.root)
        self.dot.overrideredirect(True)
        self.dot.attributes("-topmost", True)
        self.dot.attributes("-transparentcolor", CHROMA)
        self.DOT, self.GAP = 38, 10
        dw = 3 * self.DOT + 2 * self.GAP + 8
        self.dot.geometry(f"{dw}x{self.DOT + 8}+0+0")
        self.dcv = tk.Canvas(self.dot, width=dw, height=self.DOT + 8,
                             bg=CHROMA, highlightthickness=0, bd=0)
        self.dcv.pack()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        # центр и радиус тахометра FH6 (доли экрана, промерено по HUD)
        self._tach = (0.830 * sw, 0.782 * sh, 0.115 * sw)
        cx, cy, r = self._tach
        self._lights_pos = (int(cx - dw / 2), int(cy - r - self.DOT - 26))
        self._rpm_sm = None           # сглаженные обороты огней

    # ---------- Windows-специфика: layered / click-through ----------

    def _hwnd(self):
        try:
            return self._user32.GetParent(self.root.winfo_id())
        except Exception:
            return None

    def _apply_exstyle(self):
        if not self._user32:
            return
        hwnd = self._hwnd()
        if not hwnd:
            return
        style = self._user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style |= WS_EX_LAYERED
        if self.click_through:
            style |= WS_EX_TRANSPARENT
        else:
            style &= ~WS_EX_TRANSPARENT
        self._user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        # кружок на тахометре — всегда клик-сквозь, он чисто индикатор
        try:
            dhwnd = self._user32.GetParent(self.dot.winfo_id())
            if dhwnd:
                ds = self._user32.GetWindowLongW(dhwnd, GWL_EXSTYLE)
                self._user32.SetWindowLongW(dhwnd, GWL_EXSTYLE,
                                            ds | WS_EX_LAYERED | WS_EX_TRANSPARENT)
        except Exception:
            pass

    def _poll_hotkeys(self):
        """Глобальные F9/F10 через GetAsyncKeyState — работают из игры."""
        if not self._user32:
            return
        f9 = bool(self._user32.GetAsyncKeyState(VK_F9) & 0x8000)
        f10 = bool(self._user32.GetAsyncKeyState(VK_F10) & 0x8000)
        if f9 and not self._f9_was:
            self.click_through = not self.click_through
            self._apply_exstyle()
        if f10 and not self._f10_was:
            self.visible = not self.visible
            self.root.attributes("-alpha", 0.95 if self.visible else 0.0)
        self._f9_was, self._f10_was = f9, f10

    # ---------- перетаскивание ----------

    def _drag_start(self, e):
        self._dx, self._dy = e.x, e.y

    def _drag(self, e):
        self.root.geometry(f"+{self.root.winfo_x() + e.x - self._dx}"
                           f"+{self.root.winfo_y() + e.y - self._dy}")

    # ---------- цикл ----------

    def run(self):
        self._tick()
        self.root.mainloop()
        self.tel.running = False

    def _tick(self):
        self._poll_hotkeys()
        self._load_records()
        self.tel.maybe_match_ghost(self.ghost_file)
        self.tel.maybe_rescue_sprint()
        f = self.tel.frame
        fresh = f and time.time() - f["t"] <= 2.0
        stale_long = not f or time.time() - f["t"] > 4.0
        self._update_dot(bool(fresh) and not stale_long and self.visible)
        # авто-скрытие: оверлей живёт только пока идёт телеметрия Forza
        if stale_long and not self._hidden_auto:
            self._hidden_auto = True
            self.root.withdraw()
        elif not stale_long and self._hidden_auto:
            self._hidden_auto = False
            self.root.deiconify()
        if self._hidden_auto:
            self.root.after(500, self._tick)
            return
        self.cv.delete("all")
        if not fresh:
            self._outlined(self.W / 2, 52, "…", DIM, 30)
        else:
            self._draw()
        self.root.after(33, self._tick)   # ~30 FPS — кружок движется плавно

    # ---------- отрисовка ----------

    def _outlined(self, x, y, text, color, size, weight="bold"):
        """Текст с тёмной обводкой — читается на любом фоне игры."""
        for dx, dy in ((-2, 0), (2, 0), (0, -2), (0, 2),
                       (-1, -1), (1, -1), (-1, 1), (1, 1)):
            self.cv.create_text(x + dx, y + dy, text=text, fill="#000000",
                                font=("Segoe UI", size, weight))
        self.cv.create_text(x, y, text=text, fill=color,
                            font=("Segoe UI", size, weight))

    def _draw_sectors(self):
        """Полоса секторов сверху: серые — впереди, зелёные — выиграл у эталона,
        красные — проиграл; текущий сектор с белой рамкой. Под полосой —
        ± последнего сектора, как в F1."""
        k, sd = self.tel.sector_state(self.N_SECTORS)
        n = self.N_SECTORS
        m = 10                      # поля по бокам
        w = (self.W - 2 * m) / n
        y0, h = 6, 10
        prev = 0.0
        per_sector = []
        for i in range(n):
            x0 = m + i * w
            if i < len(sd):
                lost = sd[i] - prev if i > 0 else sd[i]
                prev = sd[i]
                per_sector.append(lost)
                color = GREEN if lost < 0 else (RED if lost > 0.02 else "#c9cf2e")
            else:
                color = "#3a3f4a"   # сектор ещё впереди
            outline = "#ffffff" if i == k else ""
            width = 2 if i == k else 0
            self.cv.create_rectangle(x0 + 1, y0, x0 + w - 1, y0 + h,
                                     fill=color, outline=outline, width=width)
        # запоминаем свежий сектор — показываем его ± несколько секунд
        if len(per_sector) > self._sector_shown[0]:
            self._sector_shown = (len(per_sector), per_sector[-1], time.time())
        cnt, last, at = self._sector_shown
        if cnt and time.time() - at < 4.0:
            c = GREEN if last < 0 else RED
            self._outlined(self.W - 30, 26, f"S{cnt} {'+' if last >= 0 else '−'}"
                           f"{abs(last):.2f}", c, 11, weight="normal")

    def _load_records(self):
        """records.json от лидерборда — перечитываем, если файл обновился."""
        try:
            mt = os.path.getmtime(self.RECORDS)
        except OSError:
            return
        if mt == self._records_mtime:
            return
        try:
            with open(self.RECORDS, encoding="utf-8") as f:
                self._records = json.load(f)
            self._records_mtime = mt
        except (OSError, json.JSONDecodeError):
            pass

    def _class_position(self, delta: float) -> str | None:
        """Живая позиция в классе: проекция времени круга = время эталона +
        текущая дельта. Возвращает строку вида 'P2 в A · до лидера +0.4'."""
        track = self.tel.track_name
        with self.tel.lock:
            f = self.tel.frame
            ref = self.tel.ghost_ref
        if not track or not f or not ref:
            return None
        cls = CLASSES.get((f.get("car") or {}).get("class"))
        recs = (self._records.get(track) or {})
        if not cls or cls not in recs:
            return None
        proj = ref["lap_time"] + delta
        best = recs[cls]
        pos = 1 + sum(1 for t in recs.values() if t < proj)
        gap = proj - best
        if pos == 1 and gap <= 0:
            return f"P1 в {cls} · рекордный темп ({gap:+.1f})"
        return f"P{pos} в {cls} · до рекорда {gap:+.1f}"

    def _draw_lap_banner(self) -> bool:
        """Итог только что финишированного круга (~5 с): время и сравнение
        с рекордом класса. True — баннер показан, дельту не рисуем."""
        ll = self.tel.last_lap
        if not ll or time.time() - ll["at"] > 5.0:
            return False
        lt = ll["time"]
        mm, ss = divmod(lt, 60)
        txt = f"{int(mm)}:{ss:06.3f}" if mm >= 1 else f"{ss:.3f}"
        sub, color = "", FG
        track = self.tel.track_name
        cls = CLASSES.get(ll.get("car_class"))
        recs = (self._records.get(track) or {}) if track else {}
        if cls and cls in recs:
            gap = lt - recs[cls]
            if gap < 0:
                sub, color = f"НОВЫЙ РЕКОРД класса {cls}! ({gap:+.3f})", GREEN
                if not ll.get("beeped"):
                    ll["beeped"] = True
                    try:
                        import winsound
                        winsound.Beep(1046, 150)
                        winsound.Beep(1568, 250)
                    except Exception:
                        pass
            elif gap < 0.001:
                sub, color = f"повторил рекорд класса {cls}", GREEN
            else:
                sub, color = f"класс {cls}: {gap:+.3f} к рекорду", FG
        self._outlined(self.W / 2, 52, txt, color, 32)
        if sub:
            self._outlined(self.W / 2, 92, sub, color, 12, weight="normal")
        self._outlined(self.W / 2, 120, "круг завершён", DIM, 10, weight="normal")
        return True

    def _update_dot(self, fresh):
        """Три огня над тахометром, как в F1: загораются по мере оборотов —
        жёлтый (готовься) → зелёный (идеальная точка) → красный (прокрутил).
        Точка — выученная по мощности, иначе 95% макс. оборотов: не зависит
        от набора деталей, ничего под машину подгонять не надо."""
        with self.tel.lock:
            f = self.tel.frame
        hide = True
        if fresh and f and f.get("rpm") and f.get("rpm_max"):
            car = f.get("car") or {}
            rec = carlib.get(car.get("ordinal")) or {}
            g = f.get("gear")
            if g and 1 <= g <= 10 and f["speed_ms"] > 1.0 \
                    and not self.tel.paused():
                hide = False
                tgt = (rec.get("shift_rpm") or {}).get(str(g))
                tgt = tgt or 0.95 * f["rpm_max"]
                sm = self._rpm_sm
                sm = f["rpm"] if sm is None else sm + (f["rpm"] - sm) * 0.25
                self._rpm_sm = sm
                ratio = sm / tgt
                # один режим — один огонь (никаких комбинаций)
                lights = (
                    0.90 <= ratio < 0.97,         # жёлтый — приближается
                    0.97 <= ratio <= 1.01,        # зелёный — переключайся
                    ratio > 1.01,                 # красный — прокрутил
                )
                colors = ("#c9cf2e", GREEN, RED)
                self.dcv.delete("all")
                for i, (on, c) in enumerate(zip(lights, colors)):
                    x0 = 4 + i * (self.DOT + self.GAP)
                    self.dcv.create_oval(
                        x0, 4, x0 + self.DOT, 4 + self.DOT,
                        fill=c if on else "#2a2e38",
                        outline="#000000", width=2)
                self.dot.geometry(f"+{self._lights_pos[0]}+"
                                  f"{self._lights_pos[1]}")
        if hide:
            self._rpm_sm = None
            self.dot.withdraw()
        else:
            self.dot.deiconify()

    def _draw(self):
        self._draw_sectors()
        if self.tel.paused():
            self._outlined(self.W / 2, 56, "⏸ пауза", DIM, 24)
            return
        if self._draw_lap_banner():
            if self.click_through:
                self._outlined(14, 30, "🔒", DIM, 10, weight="normal")
            return
        d = self.tel.live_delta()
        if d is None:
            if self.tel.ghost_tried:
                # новая трасса: призрака ещё нет, но заезд ПИШЕТСЯ —
                # показываем прогресс, а не мёртвую заглушку
                with self.tel.lock:
                    f, ls = self.tel.frame, self.tel.lap_start
                if f and ls:
                    dist = max(0.0, f["dist"] - ls[0])
                    t = self.tel._elapsed(f, ls)
                    mm, ss = divmod(int(t), 60)
                    self._outlined(self.W / 2, 50, "● запись маршрута",
                                   RED, 16)
                    self._outlined(self.W / 2, 84,
                                   f"{dist / 1000:.1f} км · {mm}:{ss:02d}",
                                   FG, 20)
                    self._outlined(self.W / 2, 116,
                                   "эталон появится после финиша",
                                   DIM, 10, weight="normal")
                else:
                    self._outlined(self.W / 2, 56, "нет призрака", DIM, 24)
            else:
                self._outlined(self.W / 2, 56, "…", DIM, 30)
        else:
            faster = d < 0
            txt = f"{'+' if d >= 0 else '−'}{abs(d):.3f}"
            self._outlined(self.W / 2, 56, txt, GREEN if faster else RED, 34)
            self._outlined(self.W / 2, 96,
                           "быстрее эталона" if faster else "медленнее эталона",
                           GREEN if faster else RED, 10, weight="normal")
            pos = self._class_position(d)
            if pos:
                self._outlined(self.W / 2, 122, pos, FG, 11, weight="normal")
        if self.click_through:
            self._outlined(14, 30, "🔒", DIM, 10, weight="normal")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=20440)
    ap.add_argument("--game", choices=list(PARSERS), default="auto")
    ap.add_argument("--ghost", default=None, help="файл призрака из ghosts/")
    a = ap.parse_args()
    Overlay(a.port, a.game, a.ghost).run()
