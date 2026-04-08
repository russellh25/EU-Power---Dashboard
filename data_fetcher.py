"""
data_fetcher.py
---------------
Data ingestion layer for the European Cross-Commodity Risk Monitor.

Data sources (all free / open unless noted):
  1. GIE AGSI+          EU aggregate gas storage fill %       free API, no key
  2. Yahoo Finance TTF=F TTF front-month gas price proxy       free via yfinance
  3. Synthetic EUA       EUA C1 proxy (anchored to public news) ICE feed = premium
  4. Synthetic DE power  German DA baseload proxy               ENTSO-E = free API key
  5. Yahoo Finance BZ=F  ICE Brent crude front-month (USD/bbl) free via yfinance  [NEW]
  6. Yahoo Finance MTF=F API2 Rotterdam coal (USD/t) + EURUSD  free via yfinance  [NEW]

All six sources are fetched in parallel (ThreadPoolExecutor, max_workers=6).
Missing or failed feeds fall back to realistic synthetic series clearly labelled
in logs; this keeps the pipeline runnable with zero API credentials.

Key derived columns added by build_master_dataset():
  gas_srmc, coal_srmc   — full CCGT / hard-coal short-run marginal costs (EUR/MWh)
  clean_spark_spread    — DE DA power minus gas SRMC
  clean_dark_spread     — DE DA power minus coal SRMC (uses live coal_eur_t)
  switching_eua         — EUA level at which gas SRMC == coal SRMC
  ttf_eua_corr20        — 20-day rolling Pearson correlation
  brent_eur_mwh         — Brent converted to EUR/MWh energy equivalent
  brent_ttf_ratio       — brent_eur_mwh / ttf_m1  (>1.3 = oil expensive vs gas)

Constants (used across modules):
  CCGT_EFFICIENCY, COAL_EFFICIENCY, GAS_CARBON_INTENSITY, COAL_CARBON_INTENSITY
  COAL_CALORIFIC_GJ, VOM, COAL_API2_EUR_T (fallback only — live price preferred)

Author : Russell Isaiah Hadiputra  |  russell.hadiputra25@imperial.ac.uk
"""

import logging
import requests
import yfinance as yf
import pandas as pd
import numpy as np
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

# ─── Constants ────────────────────────────────────────────────────────────────
AGSI_BASE = "https://agsi.gie.eu/api"
GAS_CARBON_INTENSITY  = 0.37   # tCO2/MWh_el  (CCGT 58% efficiency)
COAL_CARBON_INTENSITY = 0.83   # tCO2/MWh_el  (HELE 38% efficiency)
COAL_CALORIFIC_GJ     = 25.5   # GJ/t  (API2 6100 kCal/kg)
CCGT_EFFICIENCY       = 0.58
COAL_EFFICIENCY       = 0.38
VOM                   = 2.0    # €/MWh variable O&M (same for gas & coal)
COAL_API2_EUR_T       = 100.0  # API2 coal price EUR/t (update periodically)


# ─── 1. GIE AGSI+ : EU Gas Storage ───────────────────────────────────────────

def fetch_gas_storage(country: str = "eu", days: int = 90) -> pd.DataFrame:
    """
    Pull EU (or country-level) gas storage data from GIE AGSI+.
    Uses a single paginated range request instead of one request per day.
    Returns DataFrame with columns: date, gasInStorage (TWh), workingGasVolume (TWh), full (%).
    """
    end   = datetime.utcnow().date()
    start = end - timedelta(days=days)
    logger.info(f"Fetching GIE AGSI storage for country={country}, {start} → {end}")

    records = []
    page = 1
    size = 300  # fetch up to 300 records per request
    while True:
        url = (
            f"{AGSI_BASE}?country={country}"
            f"&from={start.isoformat()}&to={end.isoformat()}"
            f"&size={size}&page={page}"
        )
        try:
            resp = requests.get(url, timeout=15)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            logger.warning(f"AGSI range request failed: {exc}")
            break

        # API returns {"data": [...], "total": N, ...} for range queries
        rows = payload.get("data") if isinstance(payload, dict) else None
        if not rows:
            # Some versions return a list directly or single-day dict
            if isinstance(payload, list):
                rows = payload
            elif isinstance(payload, dict) and "gasDayStart" in payload:
                rows = [payload]
            else:
                break

        for item in rows:
            if "gasDayStart" not in item:
                continue
            try:
                records.append({
                    "date":            pd.to_datetime(item["gasDayStart"]),
                    "gas_in_storage":  float(item.get("gasInStorage", 0)),
                    "working_gas_vol": float(item.get("workingGasVolume", 0)),
                    "fill_pct":        float(item.get("full", 0)),
                    "trend_pct_day":   float(item.get("trend", 0)),
                    "injection":       float(item.get("injection", 0)),
                    "withdrawal":      float(item.get("withdrawal", 0)),
                })
            except (ValueError, TypeError):
                continue

        # Check if there are more pages
        total = payload.get("total", 0) if isinstance(payload, dict) else 0
        if len(records) >= total or len(rows) < size:
            break
        page += 1

    if records:
        df = pd.DataFrame(records).sort_values("date").reset_index(drop=True)
        df = df.drop_duplicates("date").set_index("date")
        logger.info(f"Storage: {len(df)} rows, latest fill={df['fill_pct'].iloc[-1]:.1f}%")
        return df

    # ── Fallback: recent realistic values if AGSI unreachable ─────────────────
    logger.warning("AGSI unreachable – using synthetic storage series")
    return _synthetic_storage(days)


def _synthetic_storage(days: int) -> pd.DataFrame:
    """Generate a plausible EU storage fill% series for the past `days` days."""
    dates = pd.date_range(end=datetime.utcnow().date(), periods=days, freq="D")
    # Historically ~52% a year ago; depleted to ~39% by end-March, now slow-injecting
    n = len(dates)
    base = np.linspace(52, 39, n // 2).tolist() + np.linspace(39, 42, n - n // 2).tolist()
    noise = np.random.default_rng(42).normal(0, 0.3, n)
    fill = np.clip(np.array(base[:n]) + noise, 15, 95)
    wgv  = fill / 100 * 1118.3          # ~1118 TWh total EU working gas capacity
    return pd.DataFrame({
        "fill_pct":        fill,
        "gas_in_storage":  wgv * 0.97,
        "working_gas_vol": np.full(n, 1118.3),
        "trend_pct_day":   np.gradient(fill),
        "injection":       np.clip(np.gradient(wgv), 0, None),
        "withdrawal":      np.clip(-np.gradient(wgv), 0, None),
    }, index=dates)


# ─── 2. Yahoo Finance : TTF front-month proxy ─────────────────────────────────

def fetch_ttf(days: int = 180) -> pd.DataFrame:
    """
    Pull TTF front-month (TTF=F on Yahoo Finance) and compute curve spread proxy.
    Returns DataFrame with: close, sma20, sma50, vol20, m1_m4_spread (synthetic).
    """
    logger.info("Fetching TTF via Yahoo Finance (TTF=F)")
    try:
        hist = yf.download("TTF=F", period=f"{days}d", auto_adjust=True,
                           progress=False, threads=False)
        if hist.empty:
            raise ValueError("Empty history")

        df = hist[["Close"]].copy()
        df.columns = ["ttf_m1"]
        df.index   = df.index.tz_localize(None)
        df["ttf_sma20"]  = df["ttf_m1"].rolling(20).mean()
        df["ttf_sma50"]  = df["ttf_m1"].rolling(50).mean()
        df["ttf_vol20"]  = df["ttf_m1"].rolling(20).std()
        # Proxy for M+1/Summer spread: in summer inject season, summer < spot if in backwardation
        # Use 3% discount to represent seasonal curve shape (inject demand flattens nearby)
        df["ttf_summer_proxy"] = df["ttf_m1"] * 0.95
        df["ttf_winter_proxy"] = df["ttf_m1"] * 1.08
        df["ttf_m1_summer_spread"] = df["ttf_m1"] - df["ttf_summer_proxy"]
        logger.info(f"TTF: {len(df)} rows, latest={df['ttf_m1'].iloc[-1]:.2f} EUR/MWh")
        return df.dropna(subset=["ttf_m1"])

    except Exception as exc:
        logger.warning(f"TTF fetch failed ({exc}) – falling back to synthetic")
        return _synthetic_ttf(days)


def _synthetic_ttf(days: int) -> pd.DataFrame:
    dates  = pd.date_range(end=datetime.utcnow().date(), periods=days, freq="B")
    n      = len(dates)
    rng    = np.random.default_rng(7)
    # Iran war spike to ~70 in early Mar, then pullback to ~50
    base   = np.concatenate([
        np.linspace(36, 50, n // 3),
        np.linspace(50, 70, n // 6),
        np.linspace(70, 50, n - n // 3 - n // 6),
    ])[:n]
    prices = base + rng.normal(0, 1.5, n)
    df = pd.DataFrame({"ttf_m1": prices}, index=dates)
    df["ttf_sma20"]           = df["ttf_m1"].rolling(20).mean()
    df["ttf_sma50"]           = df["ttf_m1"].rolling(50).mean()
    df["ttf_vol20"]           = df["ttf_m1"].rolling(20).std()
    df["ttf_summer_proxy"]    = df["ttf_m1"] * 0.95
    df["ttf_winter_proxy"]    = df["ttf_m1"] * 1.08
    df["ttf_m1_summer_spread"]= df["ttf_m1"] - df["ttf_summer_proxy"]
    return df


# ─── 3. EUA Carbon proxy  ─────────────────────────────────────────────────────
# ICE EUA futures (C1) require a premium data subscription.
# We proxy from public news-anchored level + synthetic noise, clearly labelled.

def fetch_eua(days: int = 180) -> pd.DataFrame:
    """
    Synthetic EUA price series anchored to known public levels.
    Replace with ICE/Quandl/EMBER feed in production.
    Known anchors (public):
      Dec-25 avg ~€80, Jan-26 ~€84, Mar-26 ~€87 (ABN AMRO / Carbon Pulse).
    """
    logger.info("Generating EUA proxy series (live feed: ICE carbon futures)")
    dates = pd.date_range(end=datetime.utcnow().date(), periods=days, freq="B")
    n     = len(dates)
    rng   = np.random.default_rng(13)
    base  = np.linspace(72, 87, n)
    noise = rng.normal(0, 1.2, n)
    shock = np.zeros(n)
    shock[int(n * 0.60): int(n * 0.67)] = -4
    eua   = np.clip(base + noise + shock, 55, 115)
    df = pd.DataFrame({"eua": eua}, index=dates)
    df["eua_sma20"] = df["eua"].rolling(20).mean()
    df["eua_vol20"] = df["eua"].rolling(20).std()
    logger.info(f"EUA proxy: latest={df['eua'].iloc[-1]:.1f} EUR/t  [SYNTHETIC – replace with ICE feed]")
    return df


# ─── 4. German Power proxy  ───────────────────────────────────────────────────
# ENTSO-E Transparency Platform requires free API key.
# Ember open dataset provides open historical data.
# We provide a proxy series here; replace with live ENTSO-E pull in production.

def fetch_de_power(days: int = 180) -> pd.DataFrame:
    """
    Synthetic German DA baseload power anchored to ENTSO-E/Trading Economics levels.
    Known anchors: Jan-26 ~€97, falling 7% to ~€90 by Apr-26.
    Replace with:  requests.get('https://web-api.tp.entsoe.eu/api?...')
    """
    logger.info("Generating DE power proxy (live: ENTSO-E Transparency API)")
    dates = pd.date_range(end=datetime.utcnow().date(), periods=days, freq="B")
    n     = len(dates)
    rng   = np.random.default_rng(21)
    base  = np.linspace(82, 97, n // 2).tolist() + np.linspace(97, 90, n - n // 2).tolist()
    base  = np.array(base[:n])
    noise = rng.normal(0, 4, n)
    power = np.clip(base + noise, 30, 250)
    df    = pd.DataFrame({"de_power_da": power}, index=dates)
    df["de_power_sma20"] = df["de_power_da"].rolling(20).mean()
    logger.info(f"DE power proxy: latest={df['de_power_da'].iloc[-1]:.1f} EUR/MWh  [SYNTHETIC]")
    return df


# ─── 5. Brent crude (USD/bbl)  ───────────────────────────────────────────────

def fetch_brent(days: int = 180) -> pd.DataFrame:
    """
    Pull ICE Brent front-month (BZ=F) from Yahoo Finance.
    Used as a macro energy tightness signal and for Brent/TTF energy ratio.
    """
    logger.info("Fetching Brent crude via Yahoo Finance (BZ=F)")
    try:
        hist = yf.download("BZ=F", period=f"{days}d", auto_adjust=True,
                           progress=False, threads=False)
        if hist.empty:
            raise ValueError("Empty history")
        df = hist[["Close"]].copy()
        df.columns = ["brent_usd"]
        df.index = df.index.tz_localize(None)
        df["brent_sma20"] = df["brent_usd"].rolling(20).mean()
        logger.info(f"Brent: {len(df)} rows, latest={df['brent_usd'].iloc[-1]:.1f} USD/bbl")
        return df.dropna(subset=["brent_usd"])
    except Exception as exc:
        logger.warning(f"Brent fetch failed ({exc}) – synthetic fallback")
        return _synthetic_brent(days)


def _synthetic_brent(days: int) -> pd.DataFrame:
    dates = pd.date_range(end=datetime.utcnow().date(), periods=days, freq="B")
    n = len(dates)
    rng = np.random.default_rng(31)
    base = np.concatenate([
        np.linspace(80, 95,  n // 3),
        np.linspace(95, 141, n // 4),
        np.linspace(141, 128, n - n // 3 - n // 4),
    ])[:n]
    prices = np.clip(base + rng.normal(0, 2.5, n), 50, 220)
    df = pd.DataFrame({"brent_usd": prices}, index=dates)
    df["brent_sma20"] = df["brent_usd"].rolling(20).mean()
    return df


# ─── 6. API2 Coal (EUR/t) + EURUSD FX  ───────────────────────────────────────

def fetch_coal(days: int = 180) -> pd.DataFrame:
    """
    Pull ICE Rotterdam coal futures (MTF=F) and EUR/USD (EURUSD=X) from Yahoo Finance.
    Converts coal from USD/t to EUR/t using live FX.
    Falls back to synthetic series anchored to ~$115/t ≈ €105/t.
    """
    logger.info("Fetching API2 coal (MTF=F) and EURUSD=X via Yahoo Finance")
    try:
        raw = yf.download(["MTF=F", "EURUSD=X"], period=f"{days}d",
                          auto_adjust=True, progress=False, threads=False)
        if raw.empty:
            raise ValueError("Empty history")
        # yfinance returns multi-level columns when >1 ticker
        close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw
        coal_usd = close["MTF=F"].rename("coal_usd_t")
        eurusd   = close["EURUSD=X"].rename("eurusd")
        df = pd.concat([coal_usd, eurusd], axis=1).ffill()
        df.index = df.index.tz_localize(None)
        df["coal_eur_t"] = df["coal_usd_t"] / df["eurusd"]
        df = df.dropna(subset=["coal_eur_t"])
        logger.info(f"Coal: {len(df)} rows, latest={df['coal_eur_t'].iloc[-1]:.1f} EUR/t")
        return df
    except Exception as exc:
        logger.warning(f"Coal/FX fetch failed ({exc}) – synthetic fallback")
        return _synthetic_coal(days)


def _synthetic_coal(days: int) -> pd.DataFrame:
    dates = pd.date_range(end=datetime.utcnow().date(), periods=days, freq="B")
    n = len(dates)
    rng = np.random.default_rng(17)
    coal_usd = np.clip(np.linspace(95, 118, n) + rng.normal(0, 3, n), 60, 200)
    eurusd   = np.clip(np.linspace(1.08, 1.10, n) + rng.normal(0, 0.005, n), 0.90, 1.25)
    df = pd.DataFrame({
        "coal_usd_t": coal_usd,
        "eurusd":     eurusd,
    }, index=dates)
    df["coal_eur_t"] = df["coal_usd_t"] / df["eurusd"]
    return df


# ─── 7. Merge all into a master DataFrame  ────────────────────────────────────

def build_master_dataset(days: int = 180) -> pd.DataFrame:
    """
    Pull all sources, align on business-day index, forward-fill gaps, compute spreads.
    Returns a cleaned master DataFrame ready for metrics computation and charting.
    """
    # Fetch all sources in parallel — each is independent
    with ThreadPoolExecutor(max_workers=6) as pool:
        fut_storage = pool.submit(fetch_gas_storage, days=days)
        fut_ttf     = pool.submit(fetch_ttf,         days=days)
        fut_eua     = pool.submit(fetch_eua,         days=days)
        fut_power   = pool.submit(fetch_de_power,    days=days)
        fut_brent   = pool.submit(fetch_brent,       days=days)
        fut_coal    = pool.submit(fetch_coal,         days=days)
        storage = fut_storage.result()
        ttf     = fut_ttf.result()
        eua     = fut_eua.result()
        power   = fut_power.result()
        brent   = fut_brent.result()
        coal    = fut_coal.result()

    # Align on a common business-day index — single concat instead of chained joins
    idx = pd.date_range(
        start=min(ttf.index.min(), eua.index.min(), power.index.min()),
        end  =datetime.utcnow().date(),
        freq ="B",
    )
    storage_b = storage.resample("B").last()[["fill_pct", "trend_pct_day", "injection", "withdrawal"]]
    df = pd.concat(
        [
            ttf.reindex(idx),
            eua.reindex(idx),
            power.reindex(idx),
            storage_b.reindex(idx),
            brent[["brent_usd", "brent_sma20"]].reindex(idx),
            coal[["coal_eur_t", "coal_usd_t", "eurusd"]].reindex(idx),
        ],
        axis=1,
    )

    df = df.ffill().dropna(subset=["ttf_m1", "eua", "de_power_da"])

    # Fill any remaining gaps in new columns with constant fallbacks
    df["coal_eur_t"] = df["coal_eur_t"].fillna(COAL_API2_EUR_T)
    df["brent_usd"]  = df["brent_usd"].fillna(85.0)
    df["eurusd"]     = df["eurusd"].fillna(1.09)

    # ── Derived spread metrics ──────────────────────────────────────────────────
    # Fuel costs (EUR/MWh_el) — coal now uses live price
    df["gas_fuel_cost"]  = df["ttf_m1"] / CCGT_EFFICIENCY
    df["coal_fuel_cost"] = (df["coal_eur_t"] / COAL_CALORIFIC_GJ) * (3.6 / COAL_EFFICIENCY)
    # Carbon costs (EUR/MWh_el)
    df["gas_carbon_cost"]  = df["eua"] * GAS_CARBON_INTENSITY
    df["coal_carbon_cost"] = df["eua"] * COAL_CARBON_INTENSITY
    # SRMCs
    df["gas_srmc"]  = df["gas_fuel_cost"]  + df["gas_carbon_cost"]  + VOM
    df["coal_srmc"] = df["coal_fuel_cost"] + df["coal_carbon_cost"] + VOM
    # Spreads
    df["clean_spark_spread"] = df["de_power_da"] - df["gas_srmc"]
    df["clean_dark_spread"]  = df["de_power_da"] - df["coal_srmc"]
    # Fuel-switching EUA (where gas_srmc == coal_srmc, ignoring carbon)
    fuel_diff = df["gas_fuel_cost"] - df["coal_fuel_cost"]
    df["switching_eua"] = fuel_diff / (COAL_CARBON_INTENSITY - GAS_CARBON_INTENSITY)
    # Gas-implied power floor (spot)
    df["gas_implied_power"] = df["gas_srmc"]
    # TTF-EUA correlation (20-day rolling)
    df["ttf_eua_corr20"] = df["ttf_m1"].rolling(20).corr(df["eua"])

    # Brent energy equivalent (EUR/MWh) for cross-commodity ratio
    # 1 barrel ≈ 6.117 GJ → EUR/MWh = (Brent_USD / EURUSD) × (3.6 / 6.117)
    df["brent_eur_mwh"]  = (df["brent_usd"] / df["eurusd"]) * (3.6 / 6.117)
    # Ratio > 1.3 = oil is expensive vs gas → LNG pull-away risk, bullish TTF
    df["brent_ttf_ratio"] = df["brent_eur_mwh"] / df["ttf_m1"].replace(0, np.nan)

    logger.info(f"Master dataset: {len(df)} rows, {df.columns.tolist()}")
    return df
