#!/usr/bin/env python3
"""Карта трассы: след (x, z) с тепловой раскраской потерь к референсу.

Зелёный участок — круг быстрее/на уровне референса, красный — потеря.
Чёрные риски поперёк следа — точки торможения референса.
Карта строится по следу референс-круга (или лучшего своего).
"""
import base64
import io
import math

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection
from matplotlib.colors import Normalize

from delta import build_reference, delta_curve, time_at, brake_markers


def _trace(lap_frames):
    return [(f["pos"][0], f["pos"][2]) for f in lap_frames if f.get("pos")]


def _cum_dist(pts):
    d = [0.0]
    for i in range(1, len(pts)):
        d.append(d[-1] + math.hypot(pts[i][0] - pts[i - 1][0],
                                    pts[i][1] - pts[i - 1][1]))
    return d


def _b64(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=120, bbox_inches="tight",
                facecolor=fig.get_facecolor())
    plt.close(fig)
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def _draw_sectors(ax, pts, cum, n_sectors=10, losses=None):
    """Границы секторов (риски поперёк трассы) + номера секторов в их середине.
    Нумерация совпадает с таблицей микросекторов в отчёте.
    losses — потери по секторам в секундах: бейдж краснеет там, где хуже."""
    import bisect as _b
    total = cum[-1]
    span_x = max(p[0] for p in pts) - min(p[0] for p in pts)
    span_z = max(p[1] for p in pts) - min(p[1] for p in pts)
    span = max(span_x, span_z)
    tick = span * 0.018          # полудлина риски
    lab_r = span * 0.045         # вылет номера от трассы

    def _at(cd, off=0):
        i = min(_b.bisect_left(cum, cd), len(pts) - 2)
        i = max(1, min(i + off, len(pts) - 2))
        x0, z0 = pts[i - 1]
        x1, z1 = pts[i + 1]
        vx, vz = x1 - x0, z1 - z0
        L = math.hypot(vx, vz) or 1.0
        nx, nz = -vz / L, vx / L   # нормаль к трассе
        return pts[i], (nx, nz)

    # риски на границах
    for k in range(1, n_sectors):
        (x, z), (nx, nz) = _at(total * k / n_sectors)
        ax.plot([x - tick * nx, x + tick * nx], [z - tick * nz, z + tick * nz],
                color="white", lw=1.4, alpha=0.85, zorder=5)
    # цвета бейджей по потерям
    if losses and any(abs(l) > 1e-9 for l in losses):
        vmax = max(0.02, max(abs(l) for l in losses))
        norm = Normalize(vmin=-vmax, vmax=vmax)
        cmap = plt.get_cmap("RdYlGn_r")
        colors = [cmap(norm(l)) for l in losses]
    else:
        colors = ["#0d6efd"] * n_sectors
    # номера в середине секторов
    for k in range(n_sectors):
        (x, z), (nx, nz) = _at(total * (k + 0.5) / n_sectors)
        lx, lz = x + lab_r * nx, z + lab_r * nz
        ax.text(lx, lz, f"S{k + 1}", color="white", fontsize=9, weight="bold",
                ha="center", va="center", zorder=6,
                bbox=dict(boxstyle="circle,pad=0.25", fc=colors[k], ec="white",
                          lw=0.8, alpha=0.95))


def track_map_b64(ref_frames, lap_frames=None, title="Карта потерь",
                  n_sectors: int = 10) -> str | None:
    """PNG base64. Если lap_frames=None — просто карта трассы без дельты."""
    pts = _trace(ref_frames)
    if len(pts) < 30:
        return None
    # замыкаем контур, если концы рядом (летучий круг)
    if math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]) < 40:
        pts = pts + [pts[0]]
    cum = _cum_dist(pts)
    total = cum[-1]
    if total < 300:
        return None

    # дельта на каждой точке следа
    if lap_frames:
        ref = build_reference(ref_frames)
        cur = build_reference(lap_frames)
        # ВАЖНО: ref/cur в игровых единицах dist, след — в GPS-метрах.
        # Переводим через отношение полных длин.
        scale = ref["lap_dist"] / total
        usable = min(ref["lap_dist"], cur["lap_dist"])
        deltas = []
        for cd in cum:
            d = min(cd * scale, usable - 0.5)
            deltas.append(time_at(cur, d) - time_at(ref, d))
        vmax = max(0.05, max(abs(x) for x in deltas))
    else:
        deltas = [0.0] * len(pts)
        vmax = 1.0

    fig, ax = plt.subplots(figsize=(7, 7))
    fig.patch.set_facecolor("#14171d")
    ax.set_facecolor("#14171d")
    segs = [[pts[i], pts[i + 1]] for i in range(len(pts) - 1)]
    vals = [(deltas[i] + deltas[i + 1]) / 2 for i in range(len(deltas) - 1)]
    norm = Normalize(vmin=-vmax, vmax=vmax)
    lc = LineCollection(segs, cmap="RdYlGn_r", norm=norm, linewidth=4, capstyle="round")
    lc.set_array(vals)
    ax.add_collection(lc)

    # маркеры торможений референса (bd в игровых dist — обратно в GPS-метры)
    if lap_frames:
        for bd in brake_markers(ref):
            i = min(range(len(cum)), key=lambda j: abs(cum[j] - bd / scale))
            x, z = pts[i]
            ax.plot(x, z, marker="s", ms=5, mfc="#14171d", mec="#ffd740", mew=1.2)

    # старт/финиш
    ax.plot(*pts[0], marker="o", ms=9, mfc="white", mec="#00d2ff", mew=2)
    ax.annotate("СТАРТ", pts[0], color="white", fontsize=8,
                xytext=(8, 8), textcoords="offset points")

    # сектора (с потерями, если есть дельта)
    if n_sectors:
        losses = None
        if lap_frames:
            import bisect as _b
            losses = []
            for k in range(n_sectors):
                i0 = min(_b.bisect_left(cum, total * k / n_sectors), len(deltas) - 1)
                i1 = min(_b.bisect_left(cum, total * (k + 1) / n_sectors), len(deltas) - 1)
                losses.append(deltas[i1] - deltas[i0])
        _draw_sectors(ax, pts, cum, n_sectors, losses)

    cb = fig.colorbar(lc, ax=ax, fraction=0.046, pad=0.04)
    cb.set_label("Δ ко времени референса, с", color="#ccc")
    cb.ax.yaxis.set_tick_params(color="#ccc", labelcolor="#ccc")
    cb.outline.set_edgecolor("#444")

    ax.set_aspect("equal")
    ax.set_title(title, color="white", fontsize=13)
    ax.axis("off")
    # LineCollection не участвует в autoscale — задаём рамки вручную
    xs = [p[0] for p in pts]; zs = [p[1] for p in pts]
    mx = (max(xs) - min(xs)) * 0.06 + 1
    mz = (max(zs) - min(zs)) * 0.06 + 1
    ax.set_xlim(min(xs) - mx, max(xs) + mx)
    ax.set_ylim(min(zs) - mz, max(zs) + mz)
    return _b64(fig)


def delta_chart_b64(ref, lap_frames) -> str:
    """График delta-time по дистанции (как в Ф1)."""
    curve = delta_curve(ref, lap_frames, n=80)
    x = [c[0] for c in curve]
    y = [c[1] for c in curve]
    fig, ax = plt.subplots(figsize=(9, 3))
    fig.patch.set_facecolor("white")
    ax.plot(x, y, color="#c22", lw=1.6)
    ax.fill_between(x, y, 0, where=[v > 0 for v in y], color="#c22", alpha=0.15)
    ax.fill_between(x, y, 0, where=[v <= 0 for v in y], color="#2a2", alpha=0.15)
    ax.axhline(0, color="#888", lw=0.8)
    ax.set_xlabel("Дистанция, м"); ax.set_ylabel("Δ, с")
    ax.set_title("Дельта к референсу (выше 0 — проигрыш)")
    ax.grid(alpha=0.3)
    return _b64(fig)
