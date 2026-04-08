"""
chart_generator.py
------------------
Produces two publication-quality charts for the daily brief.

Chart 1 — Four-panel cross-commodity dashboard
  Panel A: TTF M+1 price with SMA-20/50 and spike annotation
  Panel B: EUA front-month with SMA-20 and MSR restart marker
  Panel C: German DA power vs Gas SRMC floor and Coal SRMC (live coal price)
  Panel D: EU gas storage fill % vs 5-year average and year-ago benchmark

Chart 2 — Spread decomposition
  Panel A: Clean Spark Spread (DE CCGT 58%) — 180-day bar chart
  Panel B: Clean Dark Spread (DE Hard Coal 38%) — 180-day bar chart
  Panel C: Gas-coal switching EUA vs actual EUA with shaded regime zones

Both charts use matplotlib Agg backend and are rendered in parallel by
generate_all_charts() via ThreadPoolExecutor(max_workers=2).

All SRMC calculations use the live coal price from df["coal_eur_t"] (metric 8);
the footer note reflects the actual price used on each run.

Author : Russell Isaiah Hadiputra  |  russell.hadiputra25@imperial.ac.uk
"""

import logging
import os
import pandas as pd
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
from matplotlib.ticker import AutoMinorLocator
from datetime import datetime

from metrics_engine import (
    STORAGE_5YR_AVG_EARLY_APRIL,
    STORAGE_YEAR_AGO_EARLY_APR,
    MSR_RESTART_DATE,
)

logger = logging.getLogger(__name__)

# ─── Style ────────────────────────────────────────────────────────────────────
COLORS = {
    "gas":     "#E8820C",   # orange
    "carbon":  "#2E8B57",   # sea-green
    "power":   "#1F6BB0",   # steel-blue
    "storage": "#7B4F9E",   # purple
    "coal":    "#6B6B6B",   # grey
    "positive":"#27AE60",
    "negative":"#C0392B",
    "neutral": "#95A5A6",
    "bg":      "#F7F9FC",
    "grid":    "#E0E5EB",
    "text":    "#2C3E50",
    "sma20":   "#E74C3C",
    "sma50":   "#F39C12",
}
FONT = "DejaVu Sans"

def _style_ax(ax, ylabel="", title="", ygrid=True):
    ax.set_facecolor(COLORS["bg"])
    ax.set_ylabel(ylabel, fontsize=9, color=COLORS["text"], labelpad=6)
    ax.set_title(title, fontsize=10, fontweight="bold", color=COLORS["text"], pad=8)
    ax.tick_params(colors=COLORS["text"], labelsize=8)
    ax.spines[["top","right"]].set_visible(False)
    ax.spines[["left","bottom"]].set_color(COLORS["grid"])
    if ygrid:
        ax.yaxis.set_minor_locator(AutoMinorLocator())
        ax.grid(True, which="major", color=COLORS["grid"], linewidth=0.7, linestyle="-")
        ax.grid(True, which="minor", color=COLORS["grid"], linewidth=0.3, linestyle=":")
    ax.xaxis.set_tick_params(labelrotation=30)


# ─── Chart 1 : Four-panel cross-commodity dashboard ──────────────────────────

def chart_cross_commodity(df: pd.DataFrame, out_dir: str, as_of: str) -> str:
    fig = plt.figure(figsize=(14, 10), facecolor="white")
    fig.suptitle(
        f"European Cross-Commodity Risk Dashboard  |  {as_of}",
        fontsize=14, fontweight="bold", color=COLORS["text"], y=0.98
    )
    gs = gridspec.GridSpec(2, 2, figure=fig, hspace=0.42, wspace=0.32)

    # ── Panel A: TTF M+1 with SMA20 / SMA50 ──────────────────────────────────
    ax1 = fig.add_subplot(gs[0, 0])
    ax1.fill_between(df.index, df["ttf_m1"], alpha=0.10, color=COLORS["gas"])
    ax1.plot(df.index, df["ttf_m1"],   color=COLORS["gas"],   lw=1.8, label="TTF M+1")
    ax1.plot(df.index, df["ttf_sma20"],color=COLORS["sma20"], lw=1.0, ls="--", label="SMA-20")
    ax1.plot(df.index, df["ttf_sma50"],color=COLORS["sma50"], lw=1.0, ls="-.", label="SMA-50")
    latest_ttf = df["ttf_m1"].iloc[-1]
    ax1.axhline(latest_ttf, color=COLORS["gas"], lw=0.6, ls=":", alpha=0.5)
    ax1.annotate(f"€{latest_ttf:.1f}", xy=(df.index[-1], latest_ttf),
                 fontsize=8, color=COLORS["gas"], ha="right", va="bottom")
    _style_ax(ax1, "EUR/MWh", "① TTF M+1 Gas Price")
    ax1.legend(fontsize=7, loc="upper left", framealpha=0.7)

    # Shade price spike period dynamically: annotate only if 90d peak is >10% above current
    ttf_90d      = df["ttf_m1"].tail(90)
    peak_val     = float(ttf_90d.max())
    peak_idx_loc = df.index.get_loc(ttf_90d.idxmax())
    if (peak_val - latest_ttf) / max(latest_ttf, 1) > 0.10:
        spike_start = df.index[max(0, peak_idx_loc - 10)]
        spike_end   = df.index[min(len(df) - 1, peak_idx_loc + 10)]
        ax1.axvspan(spike_start, spike_end, alpha=0.10, color=COLORS["negative"])
        ax1.text(spike_start, peak_val * 0.97, f"Peak\n€{peak_val:.0f}", fontsize=7,
                 color=COLORS["negative"], ha="left")

    # ── Panel B: EUA Carbon Price ─────────────────────────────────────────────
    ax2 = fig.add_subplot(gs[0, 1])
    ax2.fill_between(df.index, df["eua"], alpha=0.10, color=COLORS["carbon"])
    ax2.plot(df.index, df["eua"],     color=COLORS["carbon"], lw=1.8, label="EUA front-month")
    ax2.plot(df.index, df["eua_sma20"],color=COLORS["sma20"], lw=1.0, ls="--", label="SMA-20")
    latest_eua = df["eua"].iloc[-1]
    ax2.axhline(latest_eua, color=COLORS["carbon"], lw=0.6, ls=":", alpha=0.5)
    ax2.annotate(f"€{latest_eua:.0f}/t", xy=(df.index[-1], latest_eua),
                 fontsize=8, color=COLORS["carbon"], ha="right", va="bottom")
    # Annotate MSR restart only if the date falls within the charted data range
    msr_dt = pd.Timestamp(MSR_RESTART_DATE)
    if df.index.min() <= msr_dt <= df.index.max():
        ax2.axvline(msr_dt, color=COLORS["carbon"], lw=0.8, ls=":", alpha=0.6)
        ax2.text(msr_dt, latest_eua * 0.85,
                 f"MSR restart\n{msr_dt.strftime('%b-%y')}",
                 fontsize=6.5, color=COLORS["carbon"], ha="left")
    _style_ax(ax2, "EUR/tCO₂", "② EUA Carbon Price")
    ax2.legend(fontsize=7, loc="upper left", framealpha=0.7)

    # ── Panel C: German DA Power & gas-implied floor ──────────────────────────
    ax3 = fig.add_subplot(gs[1, 0])
    ax3.fill_between(df.index, df["de_power_da"], alpha=0.10, color=COLORS["power"])
    ax3.plot(df.index, df["de_power_da"],      color=COLORS["power"], lw=1.8, label="DE DA Power")
    ax3.plot(df.index, df["gas_srmc"],          color=COLORS["gas"],   lw=1.2, ls="--",
             label="Gas SRMC (floor)")
    ax3.plot(df.index, df["coal_srmc"],         color=COLORS["coal"],  lw=1.0, ls="-.",
             label="Coal SRMC")
    latest_pw = df["de_power_da"].iloc[-1]
    ax3.annotate(f"€{latest_pw:.1f}", xy=(df.index[-1], latest_pw),
                 fontsize=8, color=COLORS["power"], ha="right", va="top")
    _style_ax(ax3, "EUR/MWh", "③ DE Day-Ahead Power & SRMC Stack")
    ax3.legend(fontsize=7, loc="upper left", framealpha=0.7)

    # ── Panel D: EU Gas Storage Fill % ────────────────────────────────────────
    ax4 = fig.add_subplot(gs[1, 1])
    if "fill_pct" in df.columns and df["fill_pct"].notna().any():
        fill_series = df["fill_pct"].dropna()
        ax4.fill_between(fill_series.index, fill_series, alpha=0.18, color=COLORS["storage"])
        ax4.plot(fill_series.index, fill_series, color=COLORS["storage"], lw=1.8, label="Fill %")
    year_ago_dt  = (pd.Timestamp(as_of) - pd.DateOffset(years=1)).strftime("%b-%y")
    ax4.axhline(STORAGE_5YR_AVG_EARLY_APRIL, color=COLORS["neutral"], lw=1.2, ls="--",
                label=f"5yr avg early Apr (~{STORAGE_5YR_AVG_EARLY_APRIL:.0f}%)")
    ax4.axhline(STORAGE_YEAR_AGO_EARLY_APR,  color=COLORS["coal"],    lw=1.0, ls=":",
                label=f"Year-ago {year_ago_dt} (~{STORAGE_YEAR_AGO_EARLY_APR:.0f}%)")
    ax4.axhline(80.0, color=COLORS["positive"], lw=1.0, ls="-.", label="EU regulation target (80%)")
    latest_fill = df["fill_pct"].dropna().iloc[-1] if "fill_pct" in df.columns else 39.0
    ax4.annotate(f"{latest_fill:.1f}%", xy=(df.index[-1], latest_fill),
                 fontsize=8, color=COLORS["storage"], ha="right", va="bottom")
    _style_ax(ax4, "% working gas vol.", "④ EU Gas Storage Fill %")
    ax4.set_ylim(0, 100)
    ax4.legend(fontsize=7, loc="lower right", framealpha=0.7)

    # ── Footer ────────────────────────────────────────────────────────────────
    fig.text(0.01, 0.01,
             "Sources: GIE AGSI+, Yahoo Finance (TTF proxy), synthetic EUA/power anchored to ICE/ENTSO-E public data  |  For internal use only",
             fontsize=6.5, color="#7F8C8D", style="italic")

    path = os.path.join(out_dir, f"chart1_cross_commodity_{as_of}.png")
    fig.savefig(path, dpi=180, bbox_inches="tight")
    plt.close(fig)
    logger.info(f"Chart 1 saved → {path}")
    return path


# ─── Chart 2 : Spread decomposition ──────────────────────────────────────────

def chart_spreads(df: pd.DataFrame, out_dir: str, as_of: str) -> str:
    fig, axes = plt.subplots(3, 1, figsize=(13, 10), facecolor="white", sharex=True)
    fig.suptitle(
        f"Cross-Commodity Spread Decomposition  |  {as_of}",
        fontsize=14, fontweight="bold", color=COLORS["text"], y=0.98
    )

    # ── A: Clean Spark Spread ─────────────────────────────────────────────────
    ax = axes[0]
    css = df["clean_spark_spread"]
    colors_css = np.where(css >= 0, COLORS["positive"], COLORS["negative"])
    ax.bar(df.index, css, color=colors_css, width=1.2, alpha=0.8)
    ax.axhline(0, color=COLORS["text"], lw=0.8)
    ax.axhline(css.mean(), color=COLORS["sma50"], lw=1.0, ls="--",
               label=f"90d avg: {css.tail(90).mean():.1f} EUR/MWh")
    _style_ax(ax, "EUR/MWh", "① Clean Spark Spread (DE CCGT 58%)")
    ax.legend(fontsize=8, framealpha=0.7)
    css_latest = float(css.iloc[-1])
    ax.annotate(f"Now: €{css_latest:.1f}", xy=(df.index[-1], css_latest),
                fontsize=8.5, color=COLORS["text"], ha="right",
                fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.3", facecolor="white", edgecolor=COLORS["grid"]))

    # ── B: Clean Dark Spread ──────────────────────────────────────────────────
    ax2 = axes[1]
    cds = df["clean_dark_spread"]
    colors_cds = np.where(cds >= 0, COLORS["positive"], COLORS["negative"])
    ax2.bar(df.index, cds, color=colors_cds, width=1.2, alpha=0.8)
    ax2.axhline(0, color=COLORS["text"], lw=0.8)
    ax2.axhline(cds.mean(), color=COLORS["sma50"], lw=1.0, ls="--",
                label=f"90d avg: {cds.tail(90).mean():.1f} EUR/MWh")
    _style_ax(ax2, "EUR/MWh", "② Clean Dark Spread (DE Hard Coal 38%)")
    ax2.legend(fontsize=8, framealpha=0.7)
    cds_latest = float(cds.iloc[-1])
    ax2.annotate(f"Now: €{cds_latest:.1f}", xy=(df.index[-1], cds_latest),
                 fontsize=8.5, color=COLORS["text"], ha="right",
                 fontweight="bold",
                 bbox=dict(boxstyle="round,pad=0.3", facecolor="white", edgecolor=COLORS["grid"]))

    # ── C: Switching EUA vs current EUA ──────────────────────────────────────
    ax3 = axes[2]
    ax3.plot(df.index, df["switching_eua"], color=COLORS["coal"],   lw=1.8,
             label="Gas–Coal Switching EUA (required)")
    ax3.plot(df.index, df["eua"],           color=COLORS["carbon"], lw=1.8,
             label="Actual EUA (front-month)")
    ax3.fill_between(df.index, df["switching_eua"], df["eua"],
                     where=(df["eua"] > df["switching_eua"]),
                     alpha=0.15, color=COLORS["positive"], label="EUA > Switch → gas cheaper")
    ax3.fill_between(df.index, df["switching_eua"], df["eua"],
                     where=(df["eua"] < df["switching_eua"]),
                     alpha=0.15, color=COLORS["negative"], label="EUA < Switch → coal cheaper")
    sw_latest  = float(df["switching_eua"].iloc[-1])
    eua_latest = float(df["eua"].iloc[-1])
    gap = eua_latest - sw_latest
    ax3.annotate(f"Gap: {gap:+.0f} EUR/t", 
                 xy=(df.index[-1], (eua_latest + sw_latest) / 2),
                 fontsize=8.5, color=COLORS["text"], ha="right",
                 fontweight="bold",
                 bbox=dict(boxstyle="round,pad=0.3", facecolor="white", edgecolor=COLORS["grid"]))
    _style_ax(ax3, "EUR/tCO₂", "③ Gas–Coal Switching EUA vs Actual EUA")
    ax3.legend(fontsize=8, framealpha=0.7)

    # ── Shared x-axis tweaks ──────────────────────────────────────────────────
    for ax in axes:
        ax.xaxis.set_tick_params(labelrotation=30)
        ax.set_facecolor(COLORS["bg"])

    coal_live = df["coal_eur_t"].iloc[-1] if "coal_eur_t" in df.columns else 100.0
    fig.text(0.01, 0.01,
             f"Note: SRMC uses TTF/CCGT_eff=0.58 for gas; API2 coal €{coal_live:.0f}/t (live MTF=F) / coal_eff=0.38.  "
             "VOM = €2/MWh.  Carbon intensities: gas 0.37, coal 0.83 tCO₂/MWh_el.",
             fontsize=6.5, color="#7F8C8D", style="italic")

    path = os.path.join(out_dir, f"chart2_spreads_{as_of}.png")
    fig.savefig(path, dpi=180, bbox_inches="tight")
    plt.close(fig)
    logger.info(f"Chart 2 saved → {path}")
    return path


def generate_all_charts(df: pd.DataFrame, out_dir: str) -> dict:
    import concurrent.futures
    os.makedirs(out_dir, exist_ok=True)
    as_of = str(df.index[-1].date())
    # Render both charts in parallel (each writes its own file)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(chart_cross_commodity, df, out_dir, as_of)
        f2 = pool.submit(chart_spreads, df, out_dir, as_of)
        return {"chart1": f1.result(), "chart2": f2.result()}
