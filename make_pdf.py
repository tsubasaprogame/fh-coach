#!/usr/bin/env python3
"""PDF-отчёт по сессии для отправки другу (ReportLab).

    python3 make_pdf.py session_narai.jsonl --out report_narai.pdf
"""
import argparse
import base64
import io
import os

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer, Table,
                                TableStyle, Image, KeepTogether)

from analyzer import (load_log, split_laps, complete_laps, is_warmup,
                      analyze_lap, consistency, theoretical_best,
                      detect_device, KMH)
from coach import build_report
from carlib import get as car_get, register_stub, display_name
from delta import build_reference, micro_sectors, top_losses
from trackmap import track_map_b64, delta_chart_b64
from report import speed_chart, inputs_chart

ACCENT = HexColor("#c22")
GRAY = HexColor("#666666")
BODY = HexColor("#333333")


def _fonts():
    reg = os.environ.get("DAIMON_CJK_FONT_REGULAR")
    bold = os.environ.get("DAIMON_CJK_FONT_BOLD")
    pdfmetrics.registerFont(TTFont("CJK", reg))
    pdfmetrics.registerFont(TTFont("CJK-Bold", bold))
    pdfmetrics.registerFontFamily("CJK", normal="CJK", bold="CJK-Bold",
                                  italic="CJK", boldItalic="CJK-Bold")


def _img(b64: str, width: cm, ratio: float) -> Image:
    data = io.BytesIO(base64.b64decode(b64.split(",", 1)[1]))
    return Image(data, width=width, height=width * ratio)


def render_pdf(log_path: str, out_path: str, device: str | None = None):
    """Вся генерация PDF — вызывается и из CLI, и из GUI."""
    _render(log_path, out_path, device)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("--out", default="report.pdf")
    ap.add_argument("--device", default=None)
    a = ap.parse_args()
    _render(a.log, a.out, a.device)


def _render(log_path: str, out_path: str, device: str | None = None):
    a = argparse.Namespace(log=log_path, out=out_path, device=device)

    _fonts()
    styles = getSampleStyleSheet()
    H1 = ParagraphStyle("H1", parent=styles["Title"], fontName="CJK-Bold",
                        fontSize=20, textColor=BODY)
    H2 = ParagraphStyle("H2", parent=styles["Heading2"], fontName="CJK-Bold",
                        fontSize=14, textColor=ACCENT, spaceBefore=16, spaceAfter=6)
    TXT = ParagraphStyle("TXT", parent=styles["Normal"], fontName="CJK",
                         fontSize=10.5, leading=15, textColor=BODY)
    META = ParagraphStyle("META", parent=TXT, textColor=GRAY, fontSize=9.5)
    TIP = ParagraphStyle("TIP", parent=TXT, spaceAfter=6)

    frames = load_log(a.log)
    all_laps = complete_laps(split_laps(frames))
    warm = {l[0]["lap"] for l in all_laps if is_warmup(l)}
    laps = [l for l in all_laps if l[0]["lap"] not in warm] or all_laps
    device = a.device or detect_device([f for l in laps for f in l])
    analyses = [analyze_lap(l, l[0]["lap"]) for l in laps]
    cons = consistency(analyses)
    best = theoretical_best(analyses)
    car = frames[-1]["car"]
    prof = car_get(car["ordinal"]) or register_stub(car)
    tips = build_report(analyses, cons, best, car=prof, device=device)["tips"]

    story = []
    story.append(Paragraph("FH Coach — отчёт по сессии", H1))
    meta = f"Трасса: Нарай-дзюку · Машина: {display_name(car)} · Ввод: {device} · Кадров: {len(frames)}"
    if warm:
        meta += f" · разогревочный круг {sorted(warm)} исключён"
    story.append(Paragraph(meta, META))
    story.append(Spacer(1, 10))

    story.append(Paragraph("Сводка по кругам", H2))
    if cons:
        story.append(Paragraph(
            f"Кругов: <b>{cons['laps']}</b> · Лучший: <b>{cons['best']} с</b> · "
            f"Средний: <b>{cons['avg']} с</b> · Разброс: <b>{cons['spread']} с</b> (σ={cons['std']})", TXT))
        story.append(Spacer(1, 4))
    rows = [["Круг", "Время", "V макс", "Полн. газ", "Тормоз", "Парус", "Блок.", "Букс."]]
    for x in analyses:
        rows.append([str(x.lap_no), f"{x.time_s:.3f} с", f"{x.top_speed_kmh:.0f}",
                     f"{x.full_throttle_pct:.0f}%", f"{x.brake_pct:.0f}%",
                     f"{x.coast_pct:.0f}%", str(x.slip_lock_events), str(x.slip_spin_events)])
    t = Table(rows)
    t.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "CJK"),
        ("FONTNAME", (0, 0), (-1, 0), "CJK-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("LINEABOVE", (0, 0), (-1, 0), 1.2, BODY),
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, BODY),
        ("LINEBELOW", (0, -1), (-1, -1), 1.2, BODY),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story.append(t)

    # дельта и карта
    best_idx = min(range(len(analyses)), key=lambda i: analyses[i].time_s or 1e9)
    ref = build_reference(laps[best_idx])
    last = laps[-1]
    sectors = micro_sectors(ref, last)
    losses = top_losses(sectors)

    story.append(Paragraph(f"Дельта к референсу (лучший круг {analyses[best_idx].lap_no})", H2))
    if losses:
        story.append(Paragraph("Главные потери: " + "; ".join(
            f"сектор {s['i']} ({s['d_start']}–{s['d_end']} м): −{s['lost']:.2f} с, "
            f"мин. скорость {s['v_min']:.0f} vs {s['v_min_ref']:.0f} км/ч"
            for s in losses), TXT))
        story.append(Spacer(1, 4))
    story.append(_img(delta_chart_b64(ref, last), 16 * cm, 0.33))
    story.append(Spacer(1, 6))
    mp = track_map_b64(laps[best_idx], last,
                       title=f"Карта потерь: круг {analyses[-1].lap_no} vs лучший")
    if mp:
        story.append(KeepTogether([_img(mp, 12 * cm, 0.83)]))
        story.append(Spacer(1, 6))

    srows = [["Сектор", "Участок", "Δ накопл.", "Потеря", "Vмин", "Vмин эталон"]]
    for s in sectors:
        srows.append([str(s["i"]), f"{s['d_start']}–{s['d_end']} м",
                      f"{s['delta']:+.3f} с", f"{s['lost']:+.3f} с",
                      f"{s['v_min']:.0f}", f"{s['v_min_ref']:.0f}"])
    st = Table(srows)
    st.setStyle(TableStyle([
        ("FONTNAME", (0, 0), (-1, -1), "CJK"),
        ("FONTNAME", (0, 0), (-1, 0), "CJK-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("LINEABOVE", (0, 0), (-1, 0), 1.2, BODY),
        ("LINEBELOW", (0, 0), (-1, 0), 0.6, BODY),
        ("LINEBELOW", (0, -1), (-1, -1), 1.2, BODY),
        ("BACKGROUND", (0, 1), (-1, -1), HexColor("#ffffff")),
        ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        *[("BACKGROUND", (0, i + 1), (-1, i + 1), HexColor("#fdeeee"))
          for i, s in enumerate(sectors) if s["lost"] > 0.05],
    ]))
    story.append(KeepTogether([st]))

    story.append(Paragraph("Графики", H2))
    story.append(_img(speed_chart(laps), 16 * cm, 0.44))
    story.append(Spacer(1, 6))
    story.append(_img(inputs_chart(last), 16 * cm, 0.66))

    story.append(Paragraph("Рекомендации тренера", H2))
    for tip in tips:
        story.append(Paragraph("• " + tip, TIP))
    story.append(Spacer(1, 8))
    story.append(Paragraph("FH Coach · анализ телеметрии, не модифицирует игру", META))

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("CJK", 8)
        canvas.setFillColor(GRAY)
        canvas.drawCentredString(A4[0] / 2, 1.2 * cm, f"FH Coach — стр. {doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(a.out, pagesize=A4, topMargin=1.8 * cm,
                            bottomMargin=1.8 * cm, leftMargin=2 * cm, rightMargin=2 * cm,
                            title="FH Coach — отчёт по сессии", author="FH Coach")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    print(f"[pdf] сохранено: {os.path.abspath(a.out)}")


if __name__ == "__main__":
    main()
