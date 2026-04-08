"""
build_desk_note.py
------------------
Generates the 2-page professional PDF desk note:
  "European Cross-Commodity Risk Pack: Gas + Carbon → Power Curve Implications"
Embeds the two generated charts as figures.
"""

import os
import re
import sys
from datetime import datetime

from data_fetcher import (
    COAL_API2_EUR_T, COAL_CALORIFIC_GJ, COAL_EFFICIENCY,
    CCGT_EFFICIENCY, GAS_CARBON_INTENSITY, COAL_CARBON_INTENSITY, VOM,
)
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_JUSTIFY
from reportlab.lib.colors import HexColor, white, black
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle,
    Image, HRFlowable, KeepTogether, PageBreak
)
from reportlab.platypus.flowables import Flowable

# ─── Colours ──────────────────────────────────────────────────────────────────
C_NAVY   = HexColor("#1A2744")
C_ORANGE = HexColor("#E8820C")
C_GREEN  = HexColor("#2E8B57")
C_BLUE   = HexColor("#1F6BB0")
C_LGREY  = HexColor("#F4F6F9")
C_DGREY  = HexColor("#5A6475")
C_RED    = HexColor("#C0392B")
C_GOLD   = HexColor("#F39C12")
C_BULL   = HexColor("#1A7A3C")
C_BEAR   = HexColor("#B03030")
C_NEUT   = HexColor("#4A5568")

W, H      = A4
LMAR      = 18 * mm
RMAR      = 18 * mm
TMAR      = 3  * mm   # gap between header band and first content element
BMAR      = 10 * mm
FOOTER_H  = 13 * mm   # footer band height (two text lines)

# ─── Styles ───────────────────────────────────────────────────────────────────
SS = getSampleStyleSheet()

def sty(name, parent="Normal", **kw):
    return ParagraphStyle(name, parent=SS[parent], **kw)

TITLE_S  = sty("Title2",  "Normal",  fontSize=19, textColor=C_NAVY,
               fontName="Helvetica-Bold", spaceAfter=6)
SUB_S    = sty("Sub",     "Normal",  fontSize=9,  textColor=C_DGREY,
               fontName="Helvetica", spaceAfter=8)
H1_S     = sty("H1",      "Normal",  fontSize=11, textColor=C_NAVY,
               fontName="Helvetica-Bold", spaceBefore=10, spaceAfter=4,
               borderPad=0)
H2_S     = sty("H2",      "Normal",  fontSize=9.5, textColor=C_BLUE,
               fontName="Helvetica-Bold", spaceBefore=6, spaceAfter=3)
BODY_S   = sty("Body",    "Normal",  fontSize=8.5, textColor=black,
               fontName="Helvetica",  leading=13, spaceAfter=5,
               alignment=TA_JUSTIFY)
BOLD_S   = sty("Bold",    "Normal",  fontSize=8.5, textColor=black,
               fontName="Helvetica-Bold", leading=13)
SMALL_S  = sty("Small",   "Normal",  fontSize=7.2, textColor=C_DGREY,
               fontName="Helvetica",  leading=10)
FOOT_S   = sty("Foot",    "Normal",  fontSize=6.8, textColor=C_DGREY,
               fontName="Helvetica",  alignment=TA_CENTER)
BIAS_S   = sty("Bias",    "Normal",  fontSize=9,   textColor=white,
               fontName="Helvetica-Bold", alignment=TA_CENTER)

def hr(color=C_NAVY, thickness=0.8):
    return HRFlowable(width="100%", thickness=thickness, color=color, spaceAfter=4, spaceBefore=2)

def sp(h=4):
    return Spacer(1, h)

def p(text, style=BODY_S):
    return Paragraph(text, style)

def h1(text):
    num = text.split(".")[0]
    rest = text[len(num)+1:].strip()
    return p(f'<font color="#E8820C"><b>{num}.</b></font> <b>{rest}</b>', H1_S)

def h2(text):
    return p(f"<b>{text}</b>", H2_S)

def bullet(items):
    rows = []
    for item in items:
        rows.append(p(f"<font color='#E8820C'>▸</font>  {item}", BODY_S))
    return rows

def centered_img(path, img_w, img_h, usable_w):
    """Wrap an Image in a single-cell Table so it centres on the page."""
    t = Table([[Image(path, width=img_w, height=img_h)]], colWidths=[usable_w])
    t.setStyle(TableStyle([
        ("ALIGN",  (0, 0), (-1, -1), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING",  (0, 0), (-1, -1), 0),
        ("RIGHTPADDING", (0, 0), (-1, -1), 0),
        ("TOPPADDING",   (0, 0), (-1, -1), 0),
        ("BOTTOMPADDING",(0, 0), (-1, -1), 0),
    ]))
    return t

# ─── Metrics table ────────────────────────────────────────────────────────────



# Prebuilt signal-style hashmap — avoids creating a new ParagraphStyle per table row
_SIG_STYLES = {
    "BULL":    sty("SigBull", "Normal", fontSize=8.5, textColor=C_BULL,
                   fontName="Helvetica-Bold", leading=13),
    "BEAR":    sty("SigBear", "Normal", fontSize=8.5, textColor=C_BEAR,
                   fontName="Helvetica-Bold", leading=13),
    "NEUTRAL": sty("SigNeut", "Normal", fontSize=8.5, textColor=C_NEUT,
                   fontName="Helvetica-Bold", leading=13),
}


def metrics_table(summary: dict):
    data = [["Metric", "Value", "Signal", "Desk Relevance"]]
    col_widths = [44*mm, 20*mm, 16*mm, 85*mm]

    for key, m in summary["metrics"].items():
        val = m["value"]
        val_str = f"{val:.1f}" if isinstance(val, float) else str(val)
        sig = m.get("signal", "NEUTRAL")
        data.append([
            Paragraph(f"<b>{m['label']}</b>", BOLD_S),
            Paragraph(f"<b>{val_str}</b><font color='#5A6475' size='7'> {m.get('unit','')}</font>", BOLD_S),
            Paragraph(f"<b>{sig}</b>", _SIG_STYLES.get(sig, _SIG_STYLES["NEUTRAL"])),
            Paragraph(m.get("description", "")[:130], SMALL_S),
        ])

    t = Table(data, colWidths=col_widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND",  (0,0), (-1,0),  C_NAVY),
        ("TEXTCOLOR",   (0,0), (-1,0),  white),
        ("FONTNAME",    (0,0), (-1,0),  "Helvetica-Bold"),
        ("FONTSIZE",    (0,0), (-1,0),  8.5),
        ("ALIGN",       (0,0), (-1,0),  "LEFT"),
        ("BOTTOMPADDING",(0,0),(-1,0),  5),
        ("TOPPADDING",  (0,0), (-1,0),  5),
        ("FONTNAME",    (0,1), (-1,-1), "Helvetica"),
        ("FONTSIZE",    (0,1), (-1,-1), 8),
        ("TOPPADDING",  (0,1), (-1,-1), 4),
        ("BOTTOMPADDING",(0,1),(-1,-1), 4),
        ("ROWBACKGROUNDS",(0,1),(-1,-1),[white, C_LGREY]),
        ("GRID",        (0,0), (-1,-1), 0.3, HexColor("#D0D7E3")),
        ("VALIGN",      (0,0), (-1,-1), "MIDDLE"),
    ]))
    return t

# ─── Bias box ─────────────────────────────────────────────────────────────────

class BiasBox(Flowable):
    """Coloured bias callout box."""
    def __init__(self, bias, signal, risk_text, width, bg_color):
        super().__init__()
        self.bias      = bias
        self.signal    = signal
        self.risk      = risk_text
        self.width     = width
        self.bg        = bg_color
        self.height    = 20 * mm

    def draw(self):
        c = self.canv
        c.setFillColor(self.bg)
        c.roundRect(0, 0, self.width, self.height, 4, fill=1, stroke=0)
        c.setFillColor(white)
        c.setFont("Helvetica-Bold", 9.5)
        c.drawString(6*mm, 12*mm, f"DESK BIAS:  {self.bias}")
        c.setFont("Helvetica", 8)
        c.drawString(6*mm, 6.5*mm, f"Signal:  {self.signal}")
        c.setFont("Helvetica", 8)
        c.drawString(6*mm, 2.5*mm, f"Key Risk:  {self.risk}")

    def wrap(self, aw, ah):
        return self.width, self.height


# ─── Page header / footer via canvas callback ──────────────────────────────────

def _on_page(canvas, doc, run_date="2026-04-04", author="Russell Isaiah Hadiputra", email="russell.hadiputra25@imperial.ac.uk"):
    canvas.saveState()
    pw, ph = A4

    # Top coloured banner
    canvas.setFillColor(C_NAVY)
    canvas.rect(0, ph - 11*mm, pw, 11*mm, fill=1, stroke=0)
    canvas.setFillColor(C_ORANGE)
    canvas.rect(0, ph - 11.8*mm, pw, 0.8*mm, fill=1, stroke=0)
    canvas.setFillColor(white)
    canvas.setFont("Helvetica-Bold", 9)
    canvas.drawString(LMAR, ph - 7.5*mm, "EU CROSS-COMMODITY RISK PACK")
    canvas.setFont("Helvetica", 8)
    canvas.drawRightString(pw - RMAR, ph - 7.5*mm, f"Gas + Carbon → Power Curve  |  {run_date}")

    # Bottom footer (two-line layout to avoid overlap)
    canvas.setFillColor(C_LGREY)
    canvas.rect(0, 0, pw, FOOTER_H, fill=1, stroke=0)
    canvas.setFillColor(C_ORANGE)
    canvas.rect(0, FOOTER_H - 0.8*mm, pw, 0.8*mm, fill=1, stroke=0)
    canvas.setFillColor(C_DGREY)
    canvas.setFont("Helvetica", 6.8)
    # Top line: author / disclaimer
    canvas.drawString(LMAR, FOOTER_H - 5.5*mm,
        f"{author}  ·  {email}  ·  For internal use only  ·  Not investment advice")
    # Bottom line: sources
    canvas.drawString(LMAR, FOOTER_H - 10*mm,
        "Sources: GIE AGSI+, ICE (EUA proxy), ENTSO-E/EPEX (power proxy), Yahoo Finance (TTF proxy)")
    canvas.restoreState()


# ─── Main build function ───────────────────────────────────────────────────────

def build_pdf(sections: dict, summary: dict, chart1_path: str, chart2_path: str, out_path: str,
              author: str = "Russell Isaiah Hadiputra", email: str = "russell.hadiputra25@imperial.ac.uk"):

    if os.path.exists(out_path):
        os.remove(out_path)
        print(f"[INFO] Removed existing file: {out_path}")

    run_date = summary.get("as_of", datetime.now().strftime("%Y-%m-%d"))
    on_page  = lambda c, d: _on_page(c, d, run_date, author, email)

    doc = SimpleDocTemplate(
        out_path,
        pagesize       = A4,
        leftMargin     = LMAR,
        rightMargin    = RMAR,
        topMargin      = TMAR + 11*mm,
        bottomMargin   = BMAR + FOOTER_H,
        title          = "EU Cross-Commodity Risk Pack",
        author         = author,
    )

    usable_w = W - LMAR - RMAR
    story    = []

    # ── Cover header ──────────────────────────────────────────────────────────
    story.append(p("EUROPEAN CROSS-COMMODITY RISK PACK", TITLE_S))
    story.append(p("Gas Tightness  ·  Carbon Supply/Policy  ·  Power Curve Implications", SUB_S))
    story.append(hr(C_ORANGE, 1.2))
    story.append(sp(2))

    # ── Today's view box ──────────────────────────────────────────────────────
    _tv_signal = sections.get("today_view_signal", "NEUTRAL")
    _tv_body   = sections.get("today_view_body", "See metric table.")
    today_data = [[Paragraph(
        f"<b>TODAY'S VIEW</b>  ({run_date}) — <font color='#C0392B'><b>{_tv_signal}</b></font><br/>"
        f"{_tv_body}",
        BODY_S)]]
    today_tbl = Table(today_data, colWidths=[usable_w])
    today_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,-1), HexColor("#EEF4FB")),
        ("BOX", (0,0), (-1,-1), 0.8, C_BLUE),
        ("LEFTPADDING",  (0,0), (-1,-1), 7),
        ("RIGHTPADDING", (0,0), (-1,-1), 7),
        ("TOPPADDING",   (0,0), (-1,-1), 6),
        ("BOTTOMPADDING",(0,0), (-1,-1), 6),
    ]))
    story += [today_tbl, sp(8)]

    # ────────────────────────────────────────────────────────────────────────
    # SECTION 1 : GAS TIGHTNESS
    # ────────────────────────────────────────────────────────────────────────
    story.append(h1("1. Gas Tightness Assessment"))
    story.append(hr(C_ORANGE, 0.5))

    story.append(h2("TTF Price & Curve Structure"))
    story += [p(sections.get("gas_ttf", "TTF narrative unavailable.")), sp(2)]

    story.append(h2("Storage: The Structural Constraint"))
    story += [p(sections.get("gas_storage", "Storage narrative unavailable.")), sp(2)]

    story.append(h2("Supply Risks"))
    story += [p(sections.get("gas_supply", "Supply narrative unavailable.")), sp(8)]

    # ────────────────────────────────────────────────────────────────────────
    # SECTION 2 : CARBON
    # ────────────────────────────────────────────────────────────────────────
    story.append(h1("2. Carbon Supply & Policy Signal"))
    story.append(hr(C_GREEN, 0.5))

    story.append(h2("EUA Price & Recent Dynamics"))
    story += [p(sections.get("carbon_price", "Carbon price narrative unavailable.")), sp(2)]

    story.append(h2("2026 Supply Tightening & Policy Catalogue"))
    story += bullet(sections.get("carbon_policy_bullets", []))
    story.append(sp(2))
    story += [p(sections.get("carbon_bottom_line", "Carbon bottom line unavailable.")), sp(8)]

    # ────────────────────────────────────────────────────────────────────────
    # SECTION 3 : POWER CURVE IMPLICATIONS
    # ────────────────────────────────────────────────────────────────────────
    story.append(h1("3. European Power Curve Implications"))
    story.append(hr(C_BLUE, 0.5))

    story.append(h2("Marginal Cost Stack — Current Numbers"))
    # Compute SRMC dynamically
    _ttf = float(summary["metrics"]["ttf_m1_price"]["value"])
    _eua = float(summary["metrics"]["eua_price"]["value"])
    _css = float(summary["metrics"]["clean_spark_spread"]["value"])
    _cds = float(summary["metrics"]["clean_dark_spread"]["value"])
    _ccgt_fuel   = round(_ttf / CCGT_EFFICIENCY, 1)
    _ccgt_carbon = round(_eua * GAS_CARBON_INTENSITY, 1)
    _ccgt_srmc   = round(_ccgt_fuel + _ccgt_carbon + VOM, 1)
    _da_power    = round(_ccgt_srmc + _css, 1)
    # Use live coal price from metric 8 if available, fall back to constant
    _coal_eur_t  = float(summary["metrics"].get("api2_coal_price", {}).get("value", COAL_API2_EUR_T))
    _coal_fuel   = round((_coal_eur_t / COAL_CALORIFIC_GJ) * (3.6 / COAL_EFFICIENCY), 1)
    _coal_carbon = round(_eua * COAL_CARBON_INTENSITY, 1)
    _coal_srmc   = round(_coal_fuel + _coal_carbon + VOM, 1)

    srmc_data = [
        [Paragraph("<b>Technology</b>", BOLD_S),
         Paragraph("<b>Fuel Cost</b>", BOLD_S),
         Paragraph("<b>Carbon Cost</b>", BOLD_S),
         Paragraph("<b>SRMC (total)</b>", BOLD_S),
         Paragraph("<b>Spread vs DA</b>", BOLD_S)],
        ["CCGT (58% eff.)",
         f"EUR{_ccgt_fuel}/MWh",
         f"EUR{_ccgt_carbon}/MWh",
         f"EUR{_ccgt_srmc}/MWh",
         Paragraph(f"<font color='#C0392B'>CSS: {_css:+.0f} EUR/MWh</font>", BODY_S)],
        ["Hard Coal (38% eff.)",
         f"EUR{_coal_fuel}/MWh",
         f"EUR{_coal_carbon}/MWh",
         f"EUR{_coal_srmc}/MWh",
         Paragraph(f"<font color='#C0392B'>CDS: {_cds:+.0f} EUR/MWh</font>", BODY_S)],
        [Paragraph(
            f"<i>Assumptions: TTF EUR{_ttf}/MWh; EUA EUR{_eua}/t; API2 coal EUR{_coal_eur_t:.0f}/t (live); "
            f"VOM EUR{VOM:.0f}/MWh; DE DA power ~EUR{_da_power}/MWh avg.</i>",
            SMALL_S), "", "", "", ""],
    ]
    srmc_t = Table(srmc_data, colWidths=[38*mm, 28*mm, 28*mm, 28*mm, 43*mm])
    srmc_t.setStyle(TableStyle([
        ("BACKGROUND", (0,0), (-1,0),  C_NAVY),
        ("TEXTCOLOR",  (0,0), (-1,0),  white),
        ("FONTNAME",   (0,0), (-1,0),  "Helvetica-Bold"),
        ("FONTSIZE",   (0,0), (-1,-1), 7.8),
        ("TOPPADDING", (0,0), (-1,-1), 3),
        ("BOTTOMPADDING",(0,0),(-1,-1),3),
        ("ROWBACKGROUNDS",(0,1),(-1,-2),[white, C_LGREY]),
        ("GRID",       (0,0), (-1,-2), 0.3, HexColor("#C0C8D8")),
        ("SPAN",       (0,-1), (-1,-1)),
        ("BACKGROUND", (0,-1),(-1,-1), HexColor("#FFF8EC")),
        ("VALIGN",     (0,0), (-1,-1), "MIDDLE"),
    ]))
    story += [srmc_t, sp(6)]

    story.append(h2("Spot: Renewables Suppressing Dispatch"))
    story += [p(sections.get("power_spot", "Power spot narrative unavailable.")), sp(2)]

    _sig = summary.get("overall_signal", "NEUTRAL")
    _fwd_view = ("Buy Cal-27 Dips" if _sig == "BULL"
                 else "Sell Cal-27 Rallies" if _sig == "BEAR"
                 else "Monitor Cal-27 for Inflection")
    story.append(h2(f"Forward Curve View: {_fwd_view}"))
    story += [p(sections.get("power_forward_intro", "The forward curve logic chain:"))]
    story += bullet(sections.get("power_forward_bullets", []))
    story.append(sp(4))

    story.append(h2("Risks to the Bull Thesis"))
    story += bullet(sections.get("power_risks", []))
    story.append(sp(8))

    # ── Bias box (dynamic: read from sections, fall back to summary) ──────────
    _bulls = summary.get("bull_count", 0)
    _bears = summary.get("bear_count", 0)
    _overall = summary.get("overall_signal", "NEUTRAL")
    story.append(BiasBox(
        bias      = sections.get("desk_bias",
                        f"{_overall}  |  Cal-27 DE baseload"),
        signal    = sections.get("signal_text",
                        f"{_bulls} BULL / {_bears} BEAR on spot metrics"),
        risk_text = sections.get("key_risk",
                        "Monitor supply-disruption and EUA policy developments"),
        width     = usable_w,
        bg_color  = C_NAVY,
    ))
    story.append(sp(8))

    # ────────────────────────────────────────────────────────────────────────
    # SECTION 4 : MONITOR METRICS TABLE
    # ────────────────────────────────────────────────────────────────────────
    story.append(h1("4. Daily Monitor Metrics"))
    story.append(hr(C_NAVY, 0.5))
    story.append(p(
        "Seven metrics are computed daily and logged to <tt>output/metrics_YYYY-MM-DD.csv</tt>. "
        "Each metric is scored BULL / NEUTRAL / BEAR with a rolling 90-day z-score.",
        BODY_S
    ))
    story += [sp(4), metrics_table(summary), sp(8)]

    # ────────────────────────────────────────────────────────────────────────
    # PAGE 3 : CHARTS  (both charts sized to fit on a single page)
    # ────────────────────────────────────────────────────────────────────────
    story.append(PageBreak())

    story.append(h1("5. Charts"))
    story.append(hr(C_NAVY, 0.5))
    story.append(sp(6))

    # Each chart is capped at 110 mm tall; width derived from aspect ratio.
    # Both are centred via a wrapper Table.
    CHART_H = 110 * mm

    # Chart 1
    story.append(p("<b>Figure 1 — Cross-Commodity Dashboard:</b> TTF M+1 with moving averages, "
                   "EUA trend with MSR marker, German DA power vs SRMC stack, and EU storage fill% "
                   "vs year-ago and 5-year average benchmarks.", SMALL_S))
    story.append(sp(4))
    if os.path.exists(chart1_path):
        c1_w = CHART_H / 0.72
        story.append(centered_img(chart1_path, c1_w, CHART_H, usable_w))
    else:
        story.append(p(f"[Chart 1 not found: {chart1_path}]", SMALL_S))

    story.append(sp(10))

    # Chart 2
    story.append(p("<b>Figure 2 — Spread Decomposition:</b> CSS and CDS bar charts over 180 days "
                   "with 90-day average reference; gas–coal switching EUA vs actual EUA with "
                   "shaded regime zones.", SMALL_S))
    story.append(sp(4))
    if os.path.exists(chart2_path):
        c2_w = CHART_H / 0.75
        story.append(centered_img(chart2_path, c2_w, CHART_H, usable_w))
    else:
        story.append(p(f"[Chart 2 not found: {chart2_path}]", SMALL_S))

    # ── Build ─────────────────────────────────────────────────────────────────
    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    print(f"[OK] PDF -> {out_path}")
    return out_path


def _parse_desk_bias(narrative: str, summary: dict) -> tuple:
    """
    Extract Desk Bias / Risk from the AI narrative's closing line.
    Falls back to summary signal counts if the pattern is not found.
    """
    match = re.search(
        r'Desk Bias[:\s]+([^\|]+?)\s*\|\s*Risk[:\s]+(.+)',
        narrative, re.IGNORECASE
    )
    if match:
        bias = match.group(1).strip().rstrip("*").strip()
        risk = match.group(2).strip().rstrip("*").strip()
    else:
        sig  = summary.get("overall_signal", "NEUTRAL")
        bias = f"{sig}  |  Cal-27 DE baseload"
        risk = "Monitor supply-disruption and EUA policy developments"
    signal_str = (
        f"{summary.get('bull_count', 0)} BULL / "
        f"{summary.get('bear_count', 0)} BEAR metrics"
    )
    return bias, signal_str, risk


def build_brief_pdf(narrative: str, summary: dict, chart1_path: str, chart2_path: str,
                    out_path: str, author: str = "Russell Isaiah Hadiputra", email: str = "russell.hadiputra25@imperial.ac.uk"):
    """
    Build a formatted daily brief PDF from the AI narrative + live metrics.
    This replaces the plain-text Markdown brief with a styled, print-ready PDF.
    """
    if os.path.exists(out_path):
        os.remove(out_path)
        print(f"[INFO] Removed existing file: {out_path}")

    run_date = summary.get("as_of", datetime.now().strftime("%Y-%m-%d"))
    on_page  = lambda c, d: _on_page(c, d, run_date, author, email)

    doc = SimpleDocTemplate(
        out_path,
        pagesize     = A4,
        leftMargin   = LMAR,
        rightMargin  = RMAR,
        topMargin    = TMAR + 11*mm,
        bottomMargin = BMAR + FOOTER_H,
        title        = "EU Cross-Commodity Daily Brief",
        author       = author,
    )

    usable_w = W - LMAR - RMAR
    story    = []

    # ── Title block ────────────────────────────────────────────────────────────
    overall = summary.get("overall_signal", "—")
    bulls   = summary.get("bull_count", 0)
    bears   = summary.get("bear_count", 0)
    story.append(p("EU CROSS-COMMODITY DAILY BRIEF", TITLE_S))
    story.append(sp(6))
    story.append(p(
        f"{run_date}  ·  Overall Signal: <b>{overall}</b>  ·  {bulls} BULL / {bears} BEAR",
        SUB_S
    ))
    story.append(hr(C_ORANGE, 1.2))
    story.append(sp(4))

    # ── AI narrative ───────────────────────────────────────────────────────────
    def _md(text):
        return re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', text)

    for line in narrative.split('\n'):
        stripped = line.strip()
        if not stripped:
            story.append(sp(3))
            continue
        # Detect section headings: lines that are entirely bold like **1. GAS**
        if re.match(r'^\*\*\d+\.', stripped):
            story.append(sp(4))
            story.append(p(_md(stripped), H1_S))
            story.append(hr(C_ORANGE, 0.4))
        else:
            story.append(p(_md(stripped), BODY_S))

    story.append(sp(8))

    # ── Desk bias box (parsed from narrative, fallback to summary signal) ─────
    _bias, _signal_str, _risk = _parse_desk_bias(narrative, summary)
    story.append(BiasBox(bias=_bias, signal=_signal_str, risk_text=_risk,
                         width=usable_w, bg_color=C_NAVY))
    story.append(sp(8))

    # ── Metrics table ──────────────────────────────────────────────────────────
    story.append(h1("Monitor Metrics"))
    story.append(hr(C_NAVY, 0.5))
    story += [sp(4), metrics_table(summary), sp(8)]

    # ── Charts (new page) ──────────────────────────────────────────────────────
    if os.path.exists(chart1_path) or os.path.exists(chart2_path):
        story.append(PageBreak())
        story.append(h1("Charts"))
        story.append(hr(C_NAVY, 0.5))
        story.append(sp(4))

        if os.path.exists(chart1_path):
            story.append(p("<b>Figure 1 — Cross-Commodity Dashboard</b>", SMALL_S))
            story.append(sp(3))
            cw = usable_w
            story.append(Image(chart1_path, width=cw, height=cw * 0.72))
            story.append(sp(10))

        if os.path.exists(chart2_path):
            story.append(p("<b>Figure 2 — Spread Decomposition</b>", SMALL_S))
            story.append(sp(3))
            cw = usable_w
            story.append(Image(chart2_path, width=cw, height=cw * 0.75))

    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    print(f"[OK] Brief PDF -> {out_path}")
    return out_path


if __name__ == "__main__":
    import glob, json as _json

    BASE    = os.path.dirname(os.path.abspath(__file__))
    OUT_DIR = os.path.join(BASE, "output")
    CHART_D = os.path.join(OUT_DIR, "charts")

    # Find latest charts
    c1s = sorted(glob.glob(os.path.join(CHART_D, "chart1_cross_commodity_*.png")))
    c2s = sorted(glob.glob(os.path.join(CHART_D, "chart2_spreads_*.png")))
    c1  = c1s[-1] if c1s else ""
    c2  = c2s[-1] if c2s else ""

    # Load latest metrics summary (provides as_of date + all metric values)
    jsons   = sorted(glob.glob(os.path.join(OUT_DIR, "metrics_summary_*.json")))
    summary = (_json.load(open(jsons[-1])) if jsons
               else {"as_of": datetime.now().strftime("%Y-%m-%d"),
                     "metrics": {}, "overall_signal": "NEUTRAL",
                     "bull_count": 0, "bear_count": 0})

    run_date = summary.get("as_of", datetime.now().strftime("%Y-%m-%d"))
    out = os.path.join(OUT_DIR, f"EU_Cross_Commodity_Risk_Pack_{run_date}.pdf")
    build_pdf({}, summary, c1, c2, out)
