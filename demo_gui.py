#!/usr/bin/env python3
"""Проигрывание записанной сессии (.jsonl) как живой — для теста GUI без игры.

    python3 demo_gui.py session_demo.jsonl --speed 8 --shots 14

Поток с заданным ускорением кладёт кадры в приложение так же, как LiveSession,
поэтому работают дашборд, советы, определение трассы и overlay.
С --shots N через N секунд делаются скриншоты (demo_shot_app.png,
demo_shot_overlay.png) и программа закрывается; без --shots — обычный показ.
"""
import argparse
import json
import threading
import time

import fh_coach_gui as gui


class FakeSession:
    """Совместимый с LiveSession объект: кадры берутся из файла."""

    def __init__(self, frames):
        self.frames = []
        self._source = frames
        self.running = False
        self.game_detected = None
        self.raw_packets = 0
        self.bad_packets = 0

    def start(self, app, speed):
        self.running = True

        def play():
            prev_t = None
            for fr in self._source:
                if not self.running:
                    break
                f = dict(fr)
                if prev_t is not None:
                    time.sleep(min(0.5, max(0.0, (f["ts_ms"] - prev_t) / 1000.0) / speed))
                prev_t = f["ts_ms"]
                f["t"] = time.time()
                self.frames.append(f)
                self.raw_packets += 1
                if self.game_detected is None:
                    self.game_detected = f.get("game", "FH5").lower()
                app._fq.put(f)
            self.running = False

        threading.Thread(target=play, daemon=True).start()

    def stop(self):
        self.running = False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log", nargs="?", default="session_demo.jsonl")
    ap.add_argument("--speed", type=float, default=8.0, help="ускорение проигрывания")
    ap.add_argument("--shots", type=float, default=0.0,
                    help="через N сек снять скриншоты и выйти")
    a = ap.parse_args()

    frames = [json.loads(l) for l in open(a.log, encoding="utf-8") if l.strip()]
    frames.sort(key=lambda x: x["ts_ms"])
    print(f"[demo] {len(frames)} кадров из {a.log}, ускорение x{a.speed}")

    app = gui.App()
    app.session = FakeSession(frames)
    app.b_start.config(text="■ Стоп")
    app.b_overlay.config(state="normal")
    app.v_status.config(text=f"[demo] проигрываю {a.log} (x{a.speed})")
    app.session.start(app, a.speed)
    app.after(2000, app.toggle_overlay)   # overlay откроется сам

    if a.shots > 0:
        def shoot():
            from PIL import ImageGrab
            sc = float(app.tk.call("tk", "scaling"))
            def grab(win, w, h, path):
                win.update_idletasks()
                x, y = win.winfo_rootx(), win.winfo_rooty()
                pad = int(8 * sc)
                ImageGrab.grab(bbox=(x - pad, y - pad,
                                     x + int(w * sc) + pad, y + int(h * sc) + pad),
                               all_screens=True).save(path)
            app.lift(); app.update()
            grab(app, app.winfo_width(), app.winfo_height(), "demo_shot_app.png")
            if app.overlay and app.overlay.winfo_exists():
                grab(app.overlay, app.overlay.W, app.overlay.H, "demo_shot_overlay.png")
            print("[demo] скриншоты сохранены: demo_shot_app.png, demo_shot_overlay.png")
            app.session.stop()
            app.after(300, app.destroy)
        app.after(int(a.shots * 1000), shoot)

    app.mainloop()


if __name__ == "__main__":
    main()
