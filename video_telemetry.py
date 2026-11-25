#!/usr/bin/env python3
"""FH5/FH6 Coach — видео-режим: извлечение псевдо-телеметрии из видео заезда.

Что извлекается из кадров:
  - скорость с цифрового спидометра HUD (OCR, Tesseract);
  - производная скорости -> оценка газа/тормоза/паруса;
  - номер круга — по счётчику кругов (опциональная область crop) или
    по сбросу пройденной дистанции (не доступно в видео -> вручную --laps).

Ограничения видео-режима: нет slip, температур шин, точного руля и RPM,
поэтому советы по тюнингу ограничены, анализ стиля — оценочный.

Пример:
  python3 video_telemetry.py --video race.mp4 --speed-crop 1550,880,300,120 \
      --out session_video.jsonl --fps 10 --game FH5
  python3 report.py session_video.jsonl --out report_video.html

Подбор области спидометра: сначала посмотрите кадр
  python3 video_telemetry.py --video race.mp4 --preview 30
(сохранит frame_preview.jpg — откройте и найдите x,y,w,h цифр скорости)
"""
import argparse
import json
import subprocess
import sys

import cv2
import numpy as np

TESS = "tessedit_char_whitelist=0123456789"


def read_speed(img: np.ndarray) -> int | None:
    """OCR цифр скорости. Предобработка: серый -> контраст -> апскейл."""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    g = cv2.resize(g, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    g = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    txt = subprocess.run(
        ["tesseract", "stdin", "stdout", "--psm", "7", "-c", TESS],
        input=cv2.imencode(".png", g)[1].tobytes(),
        capture_output=True).stdout.decode(errors="ignore").strip()
    digits = "".join(ch for ch in txt if ch.isdigit())
    if not digits:
        return None
    v = int(digits)
    # фильтр мусора: скорость в FH разумна в диапазоне 0..450 км/ч
    return v if 0 <= v <= 450 else None


def lap_from_counter(img: np.ndarray) -> int | None:
    v = read_speed(img)
    return v if v is not None and v <= 99 else None


def extract(video: str, speed_crop, lap_crop, fps: int, out: str, game: str,
            laps_manual: int | None = None):
    cap = cv2.VideoCapture(video)
    if not cap.isOpened():
        sys.exit(f"не удалось открыть видео: {video}")
    src_fps = cap.get(cv2.CAP_PROP_FPS) or 30
    step = max(1, int(round(src_fps / fps)))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    sx, sy, sw, sh = speed_crop
    frames_out = []
    prev_v = None
    prev_t = None
    i = 0
    print(f"[video] {total} кадров, шаг {step} (~{fps} fps)")
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        if i % step:
            i += 1
            continue
        t = i / src_fps
        v = read_speed(frame[sy:sy + sh, sx:sx + sw])
        if v is None and prev_v is not None:
            v = prev_v  # пропуск кадра OCR — держим последнее значение
        if v is None:
            i += 1
            continue
        lap = 0
        if lap_crop:
            lx, ly, lw, lh = lap_crop
            lv = lap_from_counter(frame[ly:ly + lh, lx:lx + lw])
            if lv is not None:
                lap = lv
        # оценка вводов по производной скорости
        accel = brake = 0.0
        if prev_v is not None and prev_t is not None:
            dt = max(0.05, t - prev_t)
            dv = (v - prev_v) / dt  # км/ч в секунду
            if dv > 6:
                accel = 0.9
            elif dv < -10:
                brake = 0.9
        prev_v, prev_t = v, t
        frames_out.append({
            "t": round(t, 3), "ts_ms": int(t * 1000), "lap": lap, "game": game,
            "speed_ms": round(v / 3.6, 3),
            "pos": [0, 0, 0], "dist": 0.0,
            "accel": accel, "brake": brake, "steer": 0.0,
            "gear": 0, "rpm": 0.0, "rpm_max": 0.0,
            "torque_nm": 0.0, "power_w": 0.0,
            "tire_temp_c": [90.0] * 4, "slip_ratio": [0.1] * 4,
            "slip_combined": [0.1] * 4, "wheel_speed": [0.0] * 4,
            "car": {"ordinal": 0, "class": 0, "pi": 0, "drivetrain": 0},
            "video_mode": True,
        })
        i += 1
        if len(frames_out) % 300 == 0:
            print(f"[video] {len(frames_out)} кадров, t={t:.0f}с, v={v} км/ч")
    cap.release()

    if laps_manual and frames_out:
        # ручное разделение на круги равными долями (если счётчик не читается)
        n = len(frames_out)
        for k, fr in enumerate(frames_out):
            fr["lap"] = min(laps_manual - 1, int(k * laps_manual / n))

    with open(out, "w") as f:
        for fr in frames_out:
            f.write(json.dumps(fr) + "\n")
    print(f"[video] готово: {len(frames_out)} кадров -> {out}")
    print("[video] дальше: python3 report.py", out, "--out report_video.html")


def preview(video: str, at_sec: float):
    cap = cv2.VideoCapture(video)
    cap.set(cv2.CAP_PROP_POS_MSEC, at_sec * 1000)
    ok, frame = cap.read()
    if not ok:
        sys.exit("не удалось прочитать кадр")
    h, w = frame.shape[:2]
    # сетка координат для подбора crop
    for x in range(0, w, 100):
        cv2.line(frame, (x, 0), (x, h), (60, 60, 60), 1)
        cv2.putText(frame, str(x), (x + 2, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 0), 1)
    for y in range(0, h, 100):
        cv2.line(frame, (0, y), (w, y), (60, 60, 60), 1)
        cv2.putText(frame, str(y), (2, y + 12), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 0), 1)
    cv2.imwrite("frame_preview.jpg", frame)
    print("[video] frame_preview.jpg сохранён — найдите область цифр скорости (x,y,w,h)")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True)
    ap.add_argument("--speed-crop", default=None, help="x,y,w,h области спидометра")
    ap.add_argument("--lap-crop", default=None, help="x,y,w,h счётчика кругов (опционально)")
    ap.add_argument("--fps", type=int, default=10)
    ap.add_argument("--out", default="session_video.jsonl")
    ap.add_argument("--game", default="FH6")
    ap.add_argument("--laps", type=int, default=None, help="число кругов вручную, если счётчик не читается")
    ap.add_argument("--preview", type=float, default=None, help="секунда видео -> frame_preview.jpg")
    a = ap.parse_args()

    if a.preview is not None:
        preview(a.video, a.preview)
        sys.exit(0)
    if not a.speed_crop:
        sys.exit("укажите --speed-crop x,y,w,h (сначала сделайте --preview)")
    sc = tuple(int(v) for v in a.speed_crop.split(","))
    lc = tuple(int(v) for v in a.lap_crop.split(",")) if a.lap_crop else None
    extract(a.video, sc, lc, a.fps, a.out, a.game, a.laps)
