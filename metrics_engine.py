"""
metrics_engine.py
-----------------
Computes 9 daily monitor metrics from the master DataFrame produced by
data_fetcher.build_master_dataset().

Each metric is a dict with: value, unit, signal (BULL/BEAR/NEUTRAL),
z_score (rolling 90-day), description, and trading_relevance.

Metric catalogue:
  1. TTF M+1 Price            EUR/MWh    Gas cost floor under power curve
  2. EU Gas Storage Fill       %          Injection-demand signal; structural TTF support
  3. EUA Front-Month           EUR/tCO2   Carbon cost; fuel-switching driver
  4. Clean Spark Spread        EUR/MWh    CCGT 58% margin; gas-on-margin signal
  5. Clean Dark Spread         EUR/MWh    Hard coal 38% margin; coal displacement signal
  6. Gas-Coal Switching EUA    EUR/tCO2   EUA level where gas SRMC == coal SRMC
  7. TTF-EUA 20d Correlation   ρ          Regime indicator: supply shock vs policy-driven
  8. API2 Coal Price           EUR/t      Live coal input to CDS and SRMC stack  [NEW]
  9. Brent M1 + Brent/TTF     USD/bbl    Energy complex tightness; LNG repricing risk [NEW]

All signals degrade gracefully: if a column is missing from the DataFrame
(e.g. first run before coal/Brent data loads), the metric falls back to a
NEUTRAL signal with the hardcoded constant as the value.

Author : Russell Isaiah Hadiputra  |  russell.hadiputra25@imperial.ac.uk
"""

import logging
import pandas as pd
import numpy as np
from typing import Dict, Any

logger = logging.getLogger(__name__)

# ─── Market structure constants (exported for use across modules) ─────────────
STORAGE_5YR_AVG_EARLY_APRIL = 38.5   # %; early April 5-yr average (GIE historical)
STORAGE_YEAR_AGO_EARLY_APR  = 52.0   # %; 1-year-ago level (April 2025)
EUA_2026_SUPPLY_CUT_PCT      = 8.0   # % YoY reduction in EUA auction supply
MSR_RESTART_DATE             = "2026-09-01"  # EU ETS Market Stability Reserve restart


def _z_score(series: pd.Series, window: int = 90) -> float:
    """Z-score of the latest value vs a rolling window."""
    recent = series.tail(window)
    if len(recent) < 10 or recent.std() == 0:
        return 0.0
    return float((recent.iloc[-1] - recent.mean()) / recent.std())


def _signal(z: float, invert: bool = False) -> str:
    threshold = 1.0
    if invert:
        z = -z
    if z > threshold:
        return "BULL"
    elif z < -threshold:
        return "BEAR"
    return "NEUTRAL"


def compute_metrics(df: pd.DataFrame, as_of: str = None) -> Dict[str, Any]:
    """
    Compute all 7 daily monitor metrics.

    Returns a dict of metric_name → dict with value, unit, signal, z_score, description.
    """
    latest = df.iloc[-1]
    as_of  = as_of or str(df.index[-1].date())

    metrics = {}

    # ── METRIC 1: TTF M+1 Price & 20/50-day momentum ─────────────────────────
    ttf_val  = float(latest["ttf_m1"])
    ttf_z    = _z_score(df["ttf_m1"])
    above_sma20 = ttf_val > float(latest.get("ttf_sma20", ttf_val))
    metrics["ttf_m1_price"] = {
        "label":        "TTF M+1 Price",
        "value":        round(ttf_val, 2),
        "unit":         "EUR/MWh",
        "sma20":        round(float(latest.get("ttf_sma20", np.nan)), 2),
        "sma50":        round(float(latest.get("ttf_sma50", np.nan)), 2),
        "signal":       _signal(ttf_z),
        "z_score":      round(ttf_z, 2),
        "above_sma20":  above_sma20,
        "description":  (
            "TTF front-month. Primary gas cost signal. Spot > 20-day SMA = near-term "
            "tightness. Sustained moves above 50-day SMA support curve-buy thesis."
        ),
        "trading_relevance": (
            "Direct input to CCGT generation cost (SRMC = TTF/0.58 + EUA×0.37 + VOM). "
            "High TTF → gas floor under power curve; bear TTF → renewable-driven suppression."
        ),
    }

    # ── METRIC 2: EU Gas Storage Fill % vs 5-yr Average ──────────────────────
    fill_val  = float(latest.get("fill_pct", 39.0))
    fill_vs_avg = fill_val - STORAGE_5YR_AVG_EARLY_APRIL
    fill_vs_yago = fill_val - STORAGE_YEAR_AGO_EARLY_APR
    # More deficit = bullish gas/power, so invert z_score sign
    fill_z    = _z_score(df.get("fill_pct", pd.Series([fill_val])))
    metrics["storage_fill"] = {
        "label":           "EU Gas Storage Fill",
        "value":           round(fill_val, 1),
        "unit":            "%",
        "vs_5yr_avg":      round(fill_vs_avg, 1),
        "vs_year_ago":     round(fill_vs_yago, 1),
        "signal":          _signal(-fill_z),    # low fill = bullish gas = BULL
        "z_score":         round(fill_z, 2),
        "description":     (
            "EU aggregate working gas storage fill % (GIE AGSI+). "
            f"5yr avg early April: ~{STORAGE_5YR_AVG_EARLY_APRIL}%. "
            f"Year-ago: ~{STORAGE_YEAR_AGO_EARLY_APR}%."
        ),
        "trading_relevance": (
            "Low storage vs history = strong injection demand through summer → "
            "structural support for TTF May–Sep. Deficit compounds winter risk premium "
            "on Cal-27 power."
        ),
    }

    # ── METRIC 3: EUA Front-Month Price ──────────────────────────────────────
    eua_val = float(latest["eua"])
    eua_z   = _z_score(df["eua"])
    metrics["eua_price"] = {
        "label":       "EUA Front-Month",
        "value":       round(eua_val, 1),
        "unit":        "EUR/tCO2",
        "supply_cut":  f"-{EUA_2026_SUPPLY_CUT_PCT}% YoY (2026 cap tightening)",
        "signal":      _signal(eua_z),
        "z_score":     round(eua_z, 2),
        "description": (
            "EU ETS carbon allowance front-month price (ICE, EUR/t). "
            "2026 supply -8% YoY; MSR injections restart Sep-26; ETS2 delayed to 2028."
        ),
        "trading_relevance": (
            "High EUA heavily penalises coal (0.83 tCO2/MWh_el) vs gas (0.37). "
            "BULL EUA → widens CSS–CDS gap; shifts marginal setter toward gas → "
            "elevates power floor."
        ),
    }

    # ── METRIC 4: Clean Spark Spread (DE CCGT) ───────────────────────────────
    css_val = float(latest["clean_spark_spread"])
    css_z   = _z_score(df["clean_spark_spread"])
    metrics["clean_spark_spread"] = {
        "label":       "Clean Spark Spread (DE CCGT)",
        "value":       round(css_val, 1),
        "unit":        "EUR/MWh",
        "formula":     "DA Power − (TTF/0.58) − (EUA×0.37) − 2",
        "signal":      _signal(css_z),
        "z_score":     round(css_z, 2),
        "description": (
            "Profit margin for a 58%-efficient CCGT running at DA market price. "
            "Negative CSS = gas peakers uneconomic at spot → renewable or coal on margin."
        ),
        "trading_relevance": (
            "Deeply negative CSS confirms gas is NOT the marginal setter in spring. "
            "Watch for CSS compression toward zero as winter demand returns → "
            "buy Cal-27 power ahead of this re-pricing."
        ),
    }

    # ── METRIC 5: Clean Dark Spread (DE Hard Coal) ────────────────────────────
    cds_val = float(latest["clean_dark_spread"])
    cds_z   = _z_score(df["clean_dark_spread"])
    metrics["clean_dark_spread"] = {
        "label":       "Clean Dark Spread (DE Hard Coal)",
        "value":       round(cds_val, 1),
        "unit":        "EUR/MWh",
        "formula":     "DA Power − (API2_coal_cost) − (EUA×0.83) − 2",
        "signal":      _signal(cds_z),
        "z_score":     round(cds_z, 2),
        "description": (
            "Profit margin for a 38%-efficient hard-coal plant. "
            "CDS < CSS = EUA has driven coal above gas in marginal-cost stack."
        ),
        "trading_relevance": (
            "When CDS < CSS, carbon is effectively forcing fuel switching to gas – "
            "a structurally bullish power signal once gas supply is constrained. "
            "Monitor gap narrowing as signal of coal displacement."
        ),
    }

    # ── METRIC 6: Gas–Power Switching EUA ────────────────────────────────────
    sw_val  = float(latest["switching_eua"])
    sw_gap  = eua_val - sw_val   # positive = EUA already above switch level
    metrics["switching_eua"] = {
        "label":              "Gas–Coal Switching EUA",
        "value":              round(sw_val, 1),
        "unit":               "EUR/tCO2",
        "current_eua":        round(eua_val, 1),
        "eua_gap_to_switch":  round(sw_gap, 1),
        "signal":             "BULL" if sw_gap > 0 else "BEAR",
        "z_score":            0.0,   # single-value derived metric
        "description": (
            "EUA level at which gas SRMC = coal SRMC (fuel-switching threshold). "
            "Formula: (TTF/CCGT_eff − Coal_fuel_cost) / (0.83 − 0.37)."
        ),
        "trading_relevance": (
            f"EUA currently {'+' if sw_gap>0 else ''}{sw_gap:.1f} EUR/t vs switching level. "
            "EUA > switching price → gas becomes cheaper than coal on an all-in basis → "
            "coal locks off, gas becomes marginal setter, power floor rises."
        ),
    }

    # ── METRIC 7: TTF–EUA 20-Day Rolling Correlation ─────────────────────────
    corr_val = float(latest.get("ttf_eua_corr20", np.nan))
    if np.isnan(corr_val):
        corr_val = float(df["ttf_eua_corr20"].dropna().iloc[-1]) if "ttf_eua_corr20" in df else 0.0
    metrics["ttf_eua_corr"] = {
        "label":       "TTF–EUA 20d Rolling Correlation",
        "value":       round(corr_val, 3),
        "unit":        "ρ",
        "signal":      "BULL" if corr_val > 0.6 else ("BEAR" if corr_val < -0.3 else "NEUTRAL"),
        "z_score":     0.0,
        "description": (
            "20-day Pearson correlation between TTF M+1 and EUA. "
            "High positive correlation = gas & carbon moving together (supply shock regime). "
            "Negative = decoupled markets (policy/fund-driven carbon)."
        ),
        "trading_relevance": (
            "In high-correlation regimes, power curve is doubly-levered to gas-tightness "
            "(direct fuel cost + carbon uplift). Regime shift to negative correlation signals "
            "carbon is leading on policy, not energy demand – re-price curve spreads."
        ),
    }

    # ── METRIC 8: API2 Coal Price (EUR/t) ────────────────────────────────────
    coal_col = "coal_eur_t" if "coal_eur_t" in df.columns else None
    coal_val = float(latest[coal_col]) if coal_col else 100.0
    coal_z   = _z_score(df[coal_col]) if coal_col else 0.0
    metrics["api2_coal_price"] = {
        "label":   "API2 Coal Price",
        "value":   round(coal_val, 1),
        "unit":    "EUR/t",
        "signal":  _signal(coal_z),   # high coal = BULL power (raises thermal floor)
        "z_score": round(coal_z, 2),
        "description": (
            "ICE Rotterdam API2 coal front-month in EUR/t (live via yfinance MTF=F + EURUSD). "
            "Previously hardcoded; now tracked daily so CDS and SRMC stack update automatically."
        ),
        "trading_relevance": (
            "Direct input to coal SRMC and CDS. Elevated coal raises the thermal generation "
            "floor under power prices and compresses CDS → structurally bullish power when "
            "coal cannot compete. High coal + high EUA = coal locked off the margin."
        ),
    }

    # ── METRIC 9: Brent M1 & Brent/TTF Energy Ratio ──────────────────────────
    brent_col = "brent_usd" if "brent_usd" in df.columns else None
    brent_val = float(latest[brent_col]) if brent_col else 85.0
    brent_z   = _z_score(df[brent_col]) if brent_col else 0.0
    ratio_val = float(latest["brent_ttf_ratio"]) if "brent_ttf_ratio" in df.columns else None
    ratio_str = f"{ratio_val:.2f}x" if ratio_val is not None else "n/a"
    # Ratio > 1.3 = oil expensive vs gas energy equivalent → LNG pull-away risk
    ratio_signal = ("BULL" if (ratio_val or 0) > 1.3
                    else "NEUTRAL" if (ratio_val or 0) > 1.0
                    else "BEAR")
    metrics["brent_m1"] = {
        "label":        "Brent M1 & Brent/TTF Ratio",
        "value":        round(brent_val, 1),
        "unit":         "USD/bbl",
        "brent_ttf_ratio": ratio_str,
        "signal":       ratio_signal,
        "z_score":      round(brent_z, 2),
        "description": (
            "ICE Brent front-month (USD/bbl) with Brent/TTF energy-equivalent ratio. "
            "Ratio = Brent (EUR/MWh equiv.) ÷ TTF M+1. Ratio > 1.3 = oil expensive vs gas."
        ),
        "trading_relevance": (
            f"Brent/TTF ratio currently {ratio_str}. "
            "High ratio signals oil markets pricing in more supply stress than gas → "
            "LNG oil-indexed contract repricing risk. Also proxy for Hormuz disruption "
            "severity: extreme Brent + low TTF = gas is the cheapest fuel, capping power upside."
        ),
    }

    # ── Summary snapshot ──────────────────────────────────────────────────────
    bull_count    = sum(1 for m in metrics.values() if m["signal"] == "BULL")
    bear_count    = sum(1 for m in metrics.values() if m["signal"] == "BEAR")
    overall       = "BULL" if bull_count > bear_count + 1 else \
                    "BEAR" if bear_count > bull_count + 1 else "NEUTRAL"

    # TTF range stats for narrative context
    ttf_series   = df["ttf_m1"]
    ttf_52w      = ttf_series.tail(252) if len(ttf_series) >= 252 else ttf_series
    ttf_90d      = ttf_series.tail(90)
    ttf_peak_idx = ttf_90d.idxmax()

    summary = {
        "as_of":              as_of,
        "overall_signal":     overall,
        "bull_count":         bull_count,
        "bear_count":         bear_count,
        "metrics":            metrics,
        # TTF range context
        "ttf_52w_high":       round(float(ttf_52w.max()), 1),
        "ttf_52w_low":        round(float(ttf_52w.min()), 1),
        "ttf_90d_high":       round(float(ttf_90d.max()), 1),
        "ttf_90d_high_date":  str(ttf_peak_idx.date()),
        # Storage year-ago reference (for narrative injection context)
        "storage_year_ago":   STORAGE_YEAR_AGO_EARLY_APR,
        "storage_5yr_avg":    STORAGE_5YR_AVG_EARLY_APRIL,
        # Policy constants
        "eua_supply_cut_pct": EUA_2026_SUPPLY_CUT_PCT,
        "msr_restart_date":   MSR_RESTART_DATE,
    }

    logger.info(
        f"Metrics computed as of {as_of}: {bull_count} BULL, {bear_count} BEAR → {overall}"
    )
    return summary
