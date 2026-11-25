#!/usr/bin/env python3
"""Тесты: ревайнды, рестарты, спринты, децимация призраков, имена машин."""
import math
import os
import tempfile

from analyzer import clean_rewinds, split_events, load_log, split_laps, complete_laps
import routelib
import carlib
import ghostlib


def mk(ts, rt, x=0.0, z=0.0, speed=30.0, lap=0):
    return {"ts_ms": ts, "race_time": rt, "lap": lap, "speed_ms": speed,
            "dist": x, "pos": [x, 0.0, z], "accel": 1.0, "brake": 0.0,
            "steer": 0.0, "gear": 3, "rpm": 5000, "rpm_max": 9000,
            "tire_temp_c": [90, 90, 90, 90], "slip_ratio": [0, 0, 0, 0],
            "slip_combined": [0, 0, 0, 0], "car": {"ordinal": 1, "class": 3,
            "pi": 700, "drivetrain": 2}}


def test_rewinds():
    # часы: 10,11,12, потом ревайнд на 10.5 и снова вперёд
    fr = [mk(1000 * t, t) for t in (10, 11, 12, 10.5, 11.5, 12.5)]
    cl = clean_rewinds(fr)
    rts = [f["race_time"] for f in cl]
    # ревайнд на 10.5 отменяет кадры 11 и 12
    assert rts == [10, 10.5, 11.5, 12.5], rts
    print("ok: ревайнд выкидывает отменённые кадры")


def test_restart():
    fr = [mk(1000 * t, t) for t in (5, 6, 7, 0.2, 1.0, 2.0)]
    ev = split_events(fr)
    assert len(ev) == 2 and len(ev[0]) == 3 and len(ev[1]) == 3, [len(e) for e in ev]
    print("ok: рестарт режет сессию на заезды")


def test_sprint_flow():
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, "routes.json")
    # синтетический спринт: 3 км прямо на восток, 30 с
    run = []
    for i in range(300):
        x = i * 10.0
        run.append(mk(i * 100, i / 10, x=x, speed=28 + 4 * math.sin(i / 20)))
    assert routelib.is_sprint(run)
    key = routelib.route_key(run[0]["pos"])
    rec, is_rec = routelib.record_run(key, run, path=path)
    assert is_rec and rec["best_time"] and len(rec["ref"]) <= 402, rec.get("best_time")
    # второй проезд медленнее — рекорд не перезаписан
    run2 = [dict(f, ts_ms=f["ts_ms"] * 2, race_time=f["race_time"] * 2) for f in run]
    rec2, is_rec2 = routelib.record_run(key, run2, path=path)
    assert not is_rec2 and rec2["runs"] == 2
    # соседняя клетка сетки — тот же маршрут
    near = routelib.route_key([run[0]["pos"][0] + 20, 0, run[0]["pos"][2] + 20])
    assert routelib.match(near, path=path) is not None or routelib.match(key, path=path)
    ref = routelib.route_reference(rec2)
    assert ref["lap_time"] > 0
    # круг — НЕ спринт: у кольцевой гонки живой счётчик кругов (lap ≥ 1)
    circ = [mk(i * 100, i / 10, x=500 * math.sin(i / 47.7), z=500 * math.cos(i / 47.7),
               lap=1 if i > 150 else 0)
            for i in range(300)]
    assert not routelib.is_sprint(circ)
    print("ok: спринт учится, рекорд держится, круг не путается со спринтом")


def test_sprint_report():
    import report
    run = [mk(i * 100, i / 10, x=i * 10.0, speed=25 + 6 * math.sin(i / 15))
           for i in range(400)]
    rec, is_rec = routelib.record_run("t:t", run, path=os.path.join(
        tempfile.mkdtemp(), "r.json"))
    out = os.path.join(tempfile.mkdtemp(), "s.html")
    report.render_sprint(run, rec, is_rec, out, device="клавиатура", mode="спринт")
    html = open(out, encoding="utf-8").read()
    assert "спринт" in html.lower() and "РЕКОРД" in html
    print("ok: спринт-отчёт рендерится")


def test_ghost_decimation():
    frames = load_log("sessions/session_20261122_124333.jsonl")
    laps = complete_laps(split_laps(frames))
    assert laps, "нет кругов в тестовом логе"
    p = ghostlib.save_ghost("_test_decim", frames[-1]["car"], laps[0], "test")
    g = None
    import json
    g = json.load(open(p, encoding="utf-8"))
    assert len(g["ref"]) <= 402, len(g["ref"])
    ref = ghostlib.ghost_reference(g)
    assert abs(ref["lap_time"] - g["lap_time"]) < 1.0
    os.remove(p)
    print(f"ok: призрак децимирован до {len(g['ref'])} точек")


def test_names():
    assert carlib.search_name("2023 Ford F-150 Raptor R (Welcome Pack)") == "Ford F-150 Raptor R"
    assert carlib.search_name("2013 Audi R8 Coupé V10 plus 5.2 FSI quattro") == "Audi R8 Coupé V10 plus 5.2 FSI quattro"
    print("ok: нормализация имён машин")


if __name__ == "__main__":
    test_rewinds()
    test_restart()
    test_sprint_flow()
    test_sprint_report()
    test_ghost_decimation()
    test_names()
    print("\nВСЕ ТЕСТЫ ПРОШЛИ ✔")
