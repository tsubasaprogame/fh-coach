#!/usr/bin/env python3
"""FH5/FH6 Coach — рекордер UDP-телеметрии Forza Horizon 5 и Forza Horizon 6.

Включение в игре: Настройки -> HUD и геймплей -> Data Out (UDP Telemetry) -> Вкл.
Укажите IP ПК с этой программой (или 127.0.0.1) и порт.
ВАЖНО для FH6: избегайте портов 5200–5300 — они заняты самой игрой.
FH6 не шлёт телеметрию в меню/паузе — записывайте только за рулём.

Запись FH5:  python3 recorder.py --game fh5 --port 1337 --out session.jsonl
Запись FH6:  python3 recorder.py --game fh6 --port 20440 --out session.jsonl
Автоопределение: --game auto
"""
import argparse
import json
import socket
import time

from games import PARSERS

FINISH = object()  # сигнал остановки для тестов


def record(port: int, out: str, game: str = "auto", dur: float | None = None,
           sock=None, idle_timeout: float | None = None):
    parser = PARSERS[game]
    own = sock is None
    if own:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("0.0.0.0", port))
        sock.settimeout(1.0)
    n = 0
    t0 = time.time()
    last_pkt = time.time()
    print(f"[recorder] слушаю UDP:{port} ({game}). Включите Data Out в игре и поезжайте. Ctrl+C — стоп.")
    with open(out, "w") as f:
        try:
            while True:
                if dur and time.time() - t0 > dur:
                    break
                if idle_timeout and n > 0 and time.time() - last_pkt > idle_timeout:
                    print("[recorder] телеметрия замолчала — останавливаюсь")
                    break
                try:
                    buf, _ = sock.recvfrom(1024)
                except socket.timeout:
                    continue
                last_pkt = time.time()
                frame = parser(buf)
                if not frame:
                    continue
                frame["t"] = round(time.time(), 4)
                for k in ("rpm", "rpm_max", "speed_ms", "dist", "steer"):
                    frame[k] = round(frame[k], 4)
                f.write(json.dumps(frame) + "\n")
                n += 1
                if n % 600 == 0:
                    print(f"[recorder] {n} кадров, {frame['game']}, круг {frame['lap']}, "
                          f"{frame['speed_ms'] * 3.6:.0f} км/ч")
        except KeyboardInterrupt:
            pass
    if own:
        sock.close()
    print(f"[recorder] готово: {n} кадров -> {out}")
    return n


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", choices=list(PARSERS), default="auto")
    ap.add_argument("--port", type=int, default=20440)
    ap.add_argument("--out", default="session.jsonl")
    ap.add_argument("--dur", type=float, default=None, help="длительность записи, сек")
    a = ap.parse_args()
    record(a.port, a.out, a.game, a.dur)
