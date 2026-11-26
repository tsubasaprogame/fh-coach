#!/usr/bin/env python3
"""FH5 Coach — HTML-отчёт с графиками."""
import argparse
import base64
import io

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from analyzer import load_log, split_laps, analyze_lap, consistency, theoretical_best, sector_times, complete_laps, is_warmup, detect_device, KMH
from coach import build_report
from carlib import get as car_get, register_stub, display_name
from delta import build_reference, micro_sectors, top_losses, delta_curve
from trackmap import track_map_b64, delta_chart_b64


def _b64(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110, bbox_inches="tight")
    plt.close(fig)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def speed_chart(laps_frames):
    fig, ax = plt.subplots(figsize=(9, 4))
    for i, lap in enumerate(laps_frames):
        x = [f["dist"] for f in lap]
        y = [f["speed_ms"] * KMH for f in lap]
        ax.plot(x, y, lw=1.2, label=f"круг {lap[0]['lap']}")
    ax.set_xlabel("Дистанция, м"); ax.set_ylabel("Скорость, км/ч")
    ax.set_title("Скорость по дистанции"); ax.legend(fontsize=8); ax.grid(alpha=0.3)
    return _b64(fig)


def inputs_chart(lap):
    fig, axs = plt.subplots(3, 1, figsize=(9, 6), sharex=True)
    x = [f["dist"] for f in lap]
    axs[0].plot(x, [f["accel"] for f in lap], color="green", lw=1)
    axs[0].set_ylabel("Газ"); axs[0].set_ylim(-0.05, 1.05)
    axs[1].plot(x, [f["brake"] for f in lap], color="red", lw=1)
    axs[1].set_ylabel("Тормоз"); axs[1].set_ylim(-0.05, 1.05)
    axs[2].plot(x, [f["steer"] for f in lap], color="blue", lw=1)
    axs[2].set_ylabel("Руль"); axs[2].set_xlabel("Дистанция, м")
    for a in axs: a.grid(alpha=0.3)
    fig.suptitle("Вводы пилота (последний полный круг)")
    return _b64(fig)


def sectors_chart(secs):
    import numpy as np
    arr = np.array(secs)
    fig, ax = plt.subplots(figsize=(7, 3.5))
    colors = plt.cm.viridis([i / max(1, arr.shape[1] - 1) for i in range(arr.shape[1])])
    left = [0] * arr.shape[0]
    for s in range(arr.shape[1]):
        ax.barh([f"круг {i+1}" for i in range(arr.shape[0])], arr[:, s], left=left, color=colors[s], label=f"сектор {s+1}")
        left = [l + v for l, v in zip(left, arr[:, s])]
    ax.invert_yaxis(); ax.set_xlabel("Время, с"); ax.legend(fontsize=8)
    ax.set_title("Секторные отрезки")
    return _b64(fig)


def render(log_path: str, out_path: str, device: str | None = None, mode: str | None = None):
    frames = load_log(log_path)
    all_laps = complete_laps(split_laps(frames))
    # разогревочный круг (старт с места) — показываем на графиках, но не считаем
    warmup_nos = {l[0]["lap"] for l in all_laps if is_warmup(l)}
    laps_frames = [l for l in all_laps if l[0]["lap"] not in warmup_nos] or all_laps
    if not laps_frames:
        raise SystemExit("В логе нет полных кругов — запишите минимум 2 круга (в игре включён UDP-вывод?).")
    if device is None:
        device = detect_device([f for l in laps_frames for f in l])
    analyses = [analyze_lap(lf, lf[0]["lap"]) for lf in laps_frames]
    cons = consistency(analyses)
    best = theoretical_best(analyses)
    car = frames[-1]["car"]
    car_prof = car_get(car["ordinal"]) or register_stub(car)
    tips = build_report(analyses, cons, best, car=car_prof, device=device)["tips"]
    secs = sector_times(laps_frames)

    img_speed = speed_chart(laps_frames)
    img_inputs = inputs_chart(laps_frames[-1])
    img_secs = sectors_chart(secs)

    # дельта-анализ: последний круг против лучшего ПОЛНОГО (референс);
    # обрезанный в начале круг занижает время — в референс не берём
    from analyzer import is_truncated
    img_map, img_delta, sectors_rows, losses_html = "", "", "", ""
    whole = [i for i, l in enumerate(laps_frames) if not is_truncated(l)] \
        or list(range(len(laps_frames)))
    best_idx = min(whole, key=lambda i: analyses[i].time_s or 1e9)
    if len(laps_frames) >= 2:
        ref = build_reference(laps_frames[best_idx])
        last = laps_frames[-1]
        img_delta = delta_chart_b64(ref, last)
        img = track_map_b64(laps_frames[best_idx], last,
                            title=f"Карта потерь: круг {analyses[-1].lap_no} vs лучший")
        img_map = img or ""
        sectors = micro_sectors(ref, last)
        sectors_rows = "".join(
            f"<tr{' style=background:#ffecec' if s['lost'] > 0.05 else ''}>"
            f"<td>{s['i']}</td><td>{s['d_start']}–{s['d_end']} м</td>"
            f"<td>{'+' if s['delta'] >= 0 else ''}{s['delta']:.3f} с</td>"
            f"<td>{'+' if s['lost'] >= 0 else ''}{s['lost']:.3f} с</td>"
            f"<td>{s['v_min']:.0f}</td><td>{s['v_min_ref']:.0f}</td></tr>"
            for s in sectors)
        losses = top_losses(sectors)
        if losses:
            losses_html = ("<p>Главные потери: " + "; ".join(
                f"сектор {s['i']} ({s['d_start']}–{s['d_end']} м): "
                f"−{s['lost']:.2f} с, мин. скорость {s['v_min']:.0f} "
                f"против {s['v_min_ref']:.0f} км/ч у эталона" for s in losses) + "</p>")
        # конкретные точки из сравнения с эталоном (торможение/газ)
        from coachtips import reference_tips
        rt = reference_tips(last, ref, sectors)
        if rt:
            losses_html += ("<p><b>Конкретные точки по трассе:</b><br>"
                            + "<br>".join("• " + t for t in rt) + "</p>")

    # качество переключений и передачи по поворотам
    shifts_html, gears_html = "", ""
    try:
        import shiftlib
        all_f = [f for l in laps_frames for f in l]
        sq = shiftlib.shift_quality(
            all_f, shift_rpm=car_prof.get("shift_rpm"),
            rpm_max=(car_prof.get("rpm_max") or 0), car_rec=car_prof)
        if sq["n"]:
            icon = {"green": "🟢", "yellow": "🟡", "red": "🔴", "early": "⚪"}
            rows = "".join(
                f"<tr style=background:{'#e8f9ee' if e['cls'] == 'green' else '#fff4e5' if e['cls'] == 'yellow' else '#ffecec' if e['cls'] == 'red' else '#f4f4f4'}>"
                f"<td>{e['gear']}→{e['gear'] + 1}</td><td>{e['rpm']}</td>"
                f"<td>{e['tgt']}</td><td>{icon[e['cls']]}</td></tr>"
                for e in sq["events"])
            shifts_html = (
                f"<h2>Переключения</h2><p>Апшифтов: {sq['n']} · "
                f"в идеальной точке: <b>{sq['score']}%</b> "
                f"(🟢 {sq['by']['green']} · 🟡 {sq['by']['yellow']} · "
                f"🔴 {sq['by']['red']} · ⚪ рано {sq['by']['early']})</p>"
                f"<table><tr><th>Переключение</th><th>Обороты</th>"
                f"<th>Точка</th><th>Оценка</th></tr>{rows}</table>")
            # явные советы по переключениям: перекрут и ранние апшифты
            seen_g = set()
            for e in sq["events"]:
                if e["gear"] in seen_g or e["cls"] == "green":
                    continue
                seen_g.add(e["gear"])
                if e["cls"] == "red":
                    tips.append(f"Переключение {e['gear']}→{e['gear'] + 1}: "
                                f"ты крутишь до {e['rpm']} — мощность там уже "
                                f"падает. Переключайся на <b>{e['tgt']}</b> "
                                f"об/мин, не дожидаясь отсечки.")
                elif e["cls"] == "early":
                    tips.append(f"Переключение {e['gear']}→{e['gear'] + 1}: "
                                f"слишком рано ({e['rpm']} против {e['tgt']}) — "
                                f"на следующей передаче попадаешь ниже пика "
                                f"момента и теряешь разгон.")
                elif e["cls"] == "yellow" and e["tgt"] > 0:
                    tips.append(f"Переключение {e['gear']}→{e['gear'] + 1}: "
                                f"чуть раньше идеала ({e['rpm']} / {e['tgt']}).")
        ref_lap = laps_frames[best_idx]
        last_lap = laps_frames[-1]
        cg = shiftlib.corner_gears(ref_lap, last_lap)
        if cg:
            rows = "".join(
                f"<tr{' style=background:#ffecec' if c['mismatch'] else ''}>"
                f"<td>{c['n']}</td><td>{c['dist']} м</td>"
                f"<td><b>{c['ref_gear']}</b></td><td>{c['ref_speed']}</td>"
                f"<td>{c['gear']}</td><td>{c['speed']}</td></tr>"
                for c in cg)
            bad = sum(1 for c in cg if c["mismatch"])
            gears_html = (
                f"<h2>Передачи по поворотам</h2>"
                f"<p>Рекомендация — передача из лучшего круга на апексе; "
                f"расхождений в последнем круге: <b>{bad}</b> из {len(cg)}. "
                f"Правильная передача ДО поворота важнее, чем позднее "
                f"переключение на выходе.</p>"
                f"<table><tr><th>Поворот</th><th>Точка</th>"
                f"<th>Передача (эталон)</th><th>V апекса (эталон)</th>"
                f"<th>Твоя передача</th><th>Твоя V</th></tr>{rows}</table>")
            # советы по передачам ДО поворота: худшие расхождения с эталоном
            mism = [c for c in cg if c["mismatch"] and c["ref_gear"]
                    and c["gear"] and 1 <= c["ref_gear"] <= 10]
            mism.sort(key=lambda c: c["speed"] - c["ref_speed"])
            for c in mism[:4]:
                tips.append(f"Поворот {c['n']} ({c['dist']} м): входи на "
                            f"<b>{c['ref_gear']}-й</b> (сейчас {c['gear']}-я). "
                            f"Эталон проходит апекс на {c['ref_speed']} км/ч "
                            f"против твоих {c['speed']} — правильная передача "
                            f"до поворота важнее позднего апшифта на выходе.")
    except Exception:
        pass


    # чистота кругов (как в райвалс): удар или съезд с трассы — грязный;
    # обрезанный в начале — время занижено, помечаем отдельно
    from analyzer import is_dirty, is_truncated
    whole_i = [i for i, l in enumerate(laps_frames) if not is_truncated(l)] \
        or list(range(len(laps_frames)))
    fastest_i = min(whole_i, key=lambda i: analyses[i].time_s or 1e9)
    dirty = [is_dirty(l, laps_frames[fastest_i]) for l in laps_frames]
    truncated = [is_truncated(l) for l in laps_frames]

    def _verdict(a, d, tr):
        if tr:
            return "⚠ обрезан — время занижено"
        return "⚠ " + d["reason"] if d["dirty"] else "✔ чистый"

    lap_rows = "".join(
        f"<tr{' style=background:#fff4e5' if (d['dirty'] or tr) else ''}>"
        f"<td>Круг {a.lap_no}</td><td>{a.time_s:.3f} с</td><td>{a.top_speed_kmh:.0f}</td>"
        f"<td>{a.full_throttle_pct:.0f}%</td><td>{a.brake_pct:.0f}%</td><td>{a.coast_pct:.0f}%</td>"
        f"<td>{a.slip_lock_events}</td><td>{a.slip_spin_events}</td>"
        f"<td>{a.steering_roughness:.2f}</td>"
        f"<td>{_verdict(a, d, tr)}</td></tr>"
        for a, d, tr in zip(analyses, dirty, truncated))

    tips_html = "".join(f"<li>{t}</li>" for t in tips)

    cons_html = ""
    if cons:
        cons_html = (f"<p>Кругов: <b>{cons['laps']}</b> · Лучший: <b>{cons['best']} с</b> · "
                     f"Средний: <b>{cons['avg']} с</b> · Разброс: <b>{cons['spread']} с</b> (σ={cons['std']})</p>")
        if best:
            cons_html += f"<p>Ближайшая цель: <b>{best:.3f} с</b> — повторяемый лучший круг, затем минус 0.5–1 с за счёт выходов из поворотов.</p>"

    # потенциальное время: сборка ЛУЧШИХ микросекторов из всех чистых кругов
    try:
        from delta import potential_time
        clean_i = [i for i in range(len(laps_frames))
                   if not dirty[i]["dirty"] and not truncated[i]] or whole_i
        pot = potential_time([laps_frames[i] for i in clean_i])
        if pot and cons:
            gain = cons["best"] - pot["time"]
            cons_html += (f"<p>💎 Потенциальное время: <b>{pot['time']:.3f} с</b> "
                          f"(−{gain:.3f} с к лучшему) — если проехать каждый из 10 "
                          f"участков так, как твой лучший заход на нём.</p>")
    except Exception:
        pass

    # эталон топа по модели трассы (кольца — за круг)
    try:
        from tracklib import TrackDB
        from track_benchmarks import benchmark
        track_name, _conf = TrackDB().identify_any(laps_frames)
        b = benchmark(track_name) if track_name else None
        if b and b["per"] == "круг" and cons:
            mine = cons["best"]
            gap = mine - b["seconds"]
            verdict = ("<b>ты на уровне топа!</b>" if gap <= 0.3
                       else f"до топа ≈ <b>{gap:.1f} с</b>")
            cons_html += (f"<p>Трасса: {track_name} · эталон топа (оценка): "
                          f"~{b['seconds']:.1f} с/круг · твой лучший {mine:.3f} с — "
                          f"{verdict}</p>")
        elif b:
            cons_html += f"<p>Трасса: {track_name} · эталон топа (оценка): ~{b['seconds']:.0f} с за {b['per']}</p>"
    except Exception:
        pass

    # эталоны: быстрейший призрак на этой машине и абсолютный
    try:
        from ghostlib import match_ghost
        ref_lap = laps_frames[fastest_i]
        g_car, _ = match_ghost(ref_lap, car_ordinal=frames[-1]["car"]["ordinal"])
        g_abs, _ = match_ghost(ref_lap)
        rec = []
        if g_car:
            rec.append(f"на этой машине: <b>{g_car['lap_time']:.3f} с</b> ({g_car['name']})")
        if g_abs and g_abs is not g_car:
            rec.append(f"абсолютный: <b>{g_abs['lap_time']:.3f} с</b> ({g_abs['name']})")
        if rec:
            cons_html += "<p>Эталоны — " + " · ".join(rec) + "</p>"
    except Exception:
        pass

    # условия: сезон/покрытие по температуре шин и пробуксовке
    # (скользкость — относительно нормы этой машины из её профиля)
    from analyzer import conditions
    base_slip = (car_prof.get("cond_baseline") or {}).get("slip_pct")
    cond = conditions([f for l in laps_frames for f in l], baseline_slip=base_slip)
    cond_line = (f" · условия: {cond['tag']} (шины {cond['tire_avg_c']}°C, "
                 f"пробуксовка {cond['slip_pct']}%)")

    car = frames[-1]["car"]
    car_line = display_name(car)
    if car_prof.get("engine_note"):
        car_line += f" · {car_prof['engine_note']}"
    import tunelib
    gears = tunelib.gear_signature([f for l in laps_frames for f in l])
    if gears:
        car_line += " · коробка: " + ", ".join(f"{g}-я {v:.2f}" for g, v in gears.items())
    html = f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<title>FH Coach — отчёт</title>
<style>
body{{font-family:Segoe UI,system-ui,sans-serif;max-width:960px;margin:24px auto;padding:0 16px;color:#1a1a1a;background:#fafafa}}
h1{{font-size:24px}} h2{{font-size:18px;margin-top:32px;border-bottom:2px solid #c22;padding-bottom:4px}}
table{{border-collapse:collapse;width:100%;background:#fff}}
td,th{{border:1px solid #ddd;padding:6px 10px;font-size:14px}}
th{{background:#222;color:#fff;text-align:left}}
.tips{{background:#fff;border:1px solid #ddd;border-radius:8px;padding:8px 20px}}
.tips li{{margin:10px 0;font-size:15px}}
img{{max-width:100%;background:#fff;border:1px solid #ddd;border-radius:8px;margin:8px 0}}
.meta{{color:#666;font-size:13px}}
</style></head><body>
<h1>🏁 FH Coach — отчёт по сессии</h1>
<p class="meta">Машина: {car_line} · ввод: {device}{f' · режим: {mode}' if mode else ''}{cond_line} · кадров в логе: {len(frames)}{
    f' · разогревочный круг {sorted(warmup_nos)} исключён из статистики' if warmup_nos else ''}</p>
<h2>Сводка по кругам</h2>{cons_html}
<table><tr><th>Круг</th><th>Время</th><th>V макс</th><th>Полн. газ</th><th>Тормоз</th><th>Парус</th>
<th>Блокировки</th><th>Пробуксовки</th><th>Шероховатость руля</th><th>Чистота</th></tr>{lap_rows}</table>
<h2>Графики</h2>
<img src="{img_speed}">
<img src="{img_inputs}">
<img src="{img_secs}">
<h2>Дельта к референсу (лучший круг сессии)</h2>{losses_html}
{f'<img src="{img_delta}">' if img_delta else ''}
{f'<img src="{img_map}">' if img_map else ''}
{f'''<table><tr><th>Сектор</th><th>Участок</th><th>Δ накопл.</th><th>Потеря в секторе</th>
<th>Vмин</th><th>Vмин эталон</th></tr>{sectors_rows}</table>''' if sectors_rows else ''}
<h2>Рекомендации тренера</h2>
<ul class="tips">{tips_html}</ul>
{shifts_html}
{gears_html}
<p class="meta">FH5 Coach · анализ телеметрии, не модифицирует игру</p>
</body></html>"""
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[report] отчёт сохранён: {out_path}")


def render_sprint(frames: list[dict], route: dict, is_record: bool,
                  out_path: str, device: str | None = None, mode: str | None = None):
    """Отчёт по спринту A→B: один проезд против лучшего своего (эталон маршрута)."""
    import routelib
    if device is None:
        device = detect_device(frames)
    a = analyze_lap(frames, 1)
    tips = build_report([a], {}, None, car=None, device=device)["tips"]
    dist_m = routelib.path_length(frames)
    ref = routelib.route_reference(route) if route.get("ref") else None

    img_speed = speed_chart([frames])
    img_inputs = inputs_chart(frames)
    img_delta, sectors_rows, losses_html = "", "", ""
    if ref:
        img_delta = delta_chart_b64(ref, frames)
        sectors = micro_sectors(ref, frames)
        sectors_rows = "".join(
            f"<tr{' style=background:#ffecec' if s['lost'] > 0.05 else ''}>"
            f"<td>{s['i']}</td><td>{s['d_start']}–{s['d_end']}</td>"
            f"<td>{'+' if s['delta'] >= 0 else ''}{s['delta']:.3f} с</td>"
            f"<td>{'+' if s['lost'] >= 0 else ''}{s['lost']:.3f} с</td>"
            f"<td>{s['v_min']:.0f}</td><td>{s['v_min_ref']:.0f}</td></tr>"
            for s in sectors)
        losses = top_losses(sectors)
        if losses:
            losses_html = ("<p>Главные потери: " + "; ".join(
                f"участок {s['d_start']}–{s['d_end']}: −{s['lost']:.2f} с "
                f"(мин. {s['v_min']:.0f} против {s['v_min_ref']:.0f} км/ч)"
                for s in losses) + "</p>")

    car = frames[-1]["car"]
    car_line = display_name(car)
    delta_total = ""
    if ref:
        d = delta_curve(ref, frames, n=1)[0][1]
        delta_total = f" · Δ к лучшему: <b>{'+' if d >= 0 else ''}{d:.3f} с</b>"
    record_html = '<p style="color:#c22;font-weight:bold">🏆 НОВЫЙ РЕКОРД МАРШРУТА!</p>' if is_record else ""
    tips_html = "".join(f"<li>{t}</li>" for t in tips)
    html = f"""<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<title>FH Coach — спринт</title>
<style>
body{{font-family:Segoe UI,system-ui,sans-serif;max-width:960px;margin:24px auto;padding:0 16px;color:#1a1a1a;background:#fafafa}}
h1{{font-size:24px}} h2{{font-size:18px;margin-top:32px;border-bottom:2px solid #c22;padding-bottom:4px}}
table{{border-collapse:collapse;width:100%;background:#fff}}
td,th{{border:1px solid #ddd;padding:6px 10px;font-size:14px}}
th{{background:#222;color:#fff;text-align:left}}
.tips{{background:#fff;border:1px solid #ddd;border-radius:8px;padding:8px 20px}}
.tips li{{margin:10px 0;font-size:15px}}
img{{max-width:100%;background:#fff;border:1px solid #ddd;border-radius:8px;margin:8px 0}}
.meta{{color:#666;font-size:13px}}
</style></head><body>
<h1>🏁 FH Coach — спринт A→B</h1>
<p class="meta">Маршрут: {route.get('name', 'неизвестный')} · машина: {car_line} · ввод: {device}{f' · режим: {mode}' if mode else ''}</p>
{record_html}
<p>Время: <b>{a.time_s:.3f} с</b> · дистанция: <b>{dist_m:.0f} м</b> ·
средняя: <b>{a.avg_speed_kmh:.0f} км/ч</b> · макс: <b>{a.top_speed_kmh:.0f} км/ч</b>{delta_total} ·
проезд №{route.get('runs', 1)} по маршруту</p>
<h2>Графики</h2>
<img src="{img_speed}">
<img src="{img_inputs}">
{f'<h2>Дельта к лучшему проезду</h2>' + losses_html + f'<img src="{img_delta}">' if img_delta else '<h2>Дельта к лучшему проезду</h2><p>Это первый проезд — он стал эталоном маршрута.</p>'}
{f'''<table><tr><th>Участок</th><th>Дистанция</th><th>Δ накопл.</th><th>Потеря</th>
<th>Vмин</th><th>Vмин эталон</th></tr>{sectors_rows}</table>''' if sectors_rows else ''}
<h2>Рекомендации тренера</h2>
<ul class="tips">{tips_html}</ul>
<p class="meta">FH Coach · анализ телеметрии, не модифицирует игру</p>
</body></html>"""
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"[report] спринт-отчёт сохранён: {out_path}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("log", help="session.jsonl из recorder.py")
    ap.add_argument("--out", default="report.html")
    ap.add_argument("--device", default=None,
                    choices=["клавиатура", "геймпад", "руль/геймпад"],
                    help="устройство ввода (по умолчанию определяется автоматически)")
    a = ap.parse_args()
    render(a.log, a.out, a.device)
