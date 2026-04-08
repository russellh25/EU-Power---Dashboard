"""
monitor.py
----------
Main orchestration entry point for the EU Cross-Commodity Risk Monitor.

Run once per trading day (cron: Mon-Fri 08:00 CET) to produce:

  output/
  ├── metrics_YYYY-MM-DD.csv                        27-column cleaned dataset
  ├── metrics_summary_YYYY-MM-DD.json               9-metric signal snapshot
  ├── EU_Cross_Commodity_Risk_Pack_YYYY-MM-DD.pdf   3-page structured desk note
  ├── charts/
  │   ├── chart1_cross_commodity_YYYY-MM-DD.png     4-panel dashboard
  │   └── chart2_spreads_YYYY-MM-DD.png             spread decomposition
  └── briefs/
      ├── daily_brief_YYYY-MM-DD.pdf                AI-generated desk brief
      └── ai_log_YYYY-MM-DD.json                    full prompt + completion log

Pipeline (parallelised):
  Step 1 — Data fetch      : 6 sources in parallel (ThreadPoolExecutor)
  Step 2 — Metrics         : 9 metrics + z-scores computed from master DataFrame
  Step 3+4 — Charts + AI   : rendered in parallel (ThreadPoolExecutor, 2 workers)
  Step 5 — PDF assembly    : both PDFs built in parallel (ThreadPoolExecutor, 2 workers)

Usage:
  python monitor.py                          # full run with AI narrative
  python monitor.py --no-ai                  # skip Claude, use rule-based fallback
  python monitor.py --days 90               # shorter lookback
  ANTHROPIC_API_KEY=sk-ant-... python monitor.py

Author : Russell Isaiah Hadiputra  |  russell.hadiputra25@imperial.ac.uk
"""

import os
import sys
import json
import logging
import argparse
from datetime import datetime

# ── Configure logging ─────────────────────────────────────────────────────────
logging.basicConfig(
    level   = logging.INFO,
    format  = "%(asctime)s  %(levelname)-8s  %(name)s  %(message)s",
    datefmt = "%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("monitor")

# ── Import project modules ────────────────────────────────────────────────────
from data_fetcher    import build_master_dataset
from metrics_engine  import compute_metrics
from chart_generator import generate_all_charts
from ai_narrator     import generate_narrative
from build_desk_note import build_brief_pdf, build_pdf


# ─── Paths ────────────────────────────────────────────────────────────────────
BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "output")
CHART_DIR  = os.path.join(OUTPUT_DIR, "charts")
BRIEF_DIR  = os.path.join(OUTPUT_DIR, "briefs")


def _write_brief(narrative: str, summary: dict, chart_paths: dict, out_dir: str) -> str:
    """Write the concise daily brief PDF (output/briefs/)."""
    as_of = summary["as_of"]
    c1    = chart_paths.get("chart1", "")
    c2    = chart_paths.get("chart2", "")
    path  = os.path.join(out_dir, f"daily_brief_{as_of}.pdf")
    build_brief_pdf(narrative, summary, c1, c2, path)
    logger.info(f"Daily brief PDF → {path}")
    return path


def _write_risk_pack(sections: dict, summary: dict, chart_paths: dict, out_dir: str) -> str:
    """Write the comprehensive 5-section risk pack PDF (output/)."""
    as_of = summary["as_of"]
    c1    = chart_paths.get("chart1", "")
    c2    = chart_paths.get("chart2", "")
    path  = os.path.join(out_dir, f"EU_Cross_Commodity_Risk_Pack_{as_of}.pdf")
    build_pdf(sections, summary, c1, c2, path)
    logger.info(f"Risk pack PDF → {path}")
    return path


def run(data_days: int = 180, use_ai: bool = True) -> dict:
    """
    Full pipeline:
      1. Fetch data  →  master DataFrame
      2. Compute metrics
      3. Generate charts
      4. AI narrative
      5. Assemble & write brief
    Returns dict of output file paths.
    """
    os.makedirs(CHART_DIR, exist_ok=True)
    os.makedirs(BRIEF_DIR, exist_ok=True)

    logger.info("=" * 60)
    logger.info("EU Cross-Commodity Risk Monitor – starting run")
    logger.info("=" * 60)

    # ── Step 1: Data ──────────────────────────────────────────────────────────
    logger.info("STEP 1/5  Fetching data ...")
    df = build_master_dataset(days=data_days)
    as_of = str(df.index[-1].date())

    # Save cleaned CSV
    csv_path = os.path.join(OUTPUT_DIR, f"metrics_{as_of}.csv")
    df.to_csv(csv_path)
    logger.info(f"Dataset saved → {csv_path}  ({len(df)} rows, {len(df.columns)} cols)")

    # ── Step 2: Metrics ───────────────────────────────────────────────────────
    logger.info("STEP 2/5  Computing metrics ...")
    summary = compute_metrics(df, as_of=as_of)

    # Save metrics JSON
    metrics_json_path = os.path.join(OUTPUT_DIR, f"metrics_summary_{as_of}.json")
    with open(metrics_json_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, default=str)
    logger.info(f"Metrics JSON → {metrics_json_path}")

    # ── Steps 3 & 4: Charts + AI narrative in parallel (fully independent) ──────
    import concurrent.futures as _cf
    logger.info("STEP 3+4/5  Generating charts & AI narrative in parallel ...")

    def _run_ai():
        if use_ai and os.environ.get("ANTHROPIC_API_KEY"):
            return generate_narrative(summary, BRIEF_DIR)
        from ai_narrator import _fallback_output
        return _fallback_output(summary)

    with _cf.ThreadPoolExecutor(max_workers=2) as pool:
        fut_charts = pool.submit(generate_all_charts, df, CHART_DIR)
        fut_ai     = pool.submit(_run_ai)
        chart_paths         = fut_charts.result()
        narrative, sections = fut_ai.result()

    # ── Step 5: Both PDFs in parallel (fully independent) ─────────────────────
    logger.info("STEP 5/5  Building PDFs ...")
    with _cf.ThreadPoolExecutor(max_workers=2) as pool:
        fut_brief = pool.submit(_write_brief,     narrative, summary, chart_paths, BRIEF_DIR)
        fut_rp    = pool.submit(_write_risk_pack, sections,  summary, chart_paths, OUTPUT_DIR)
        brief_path     = fut_brief.result()
        risk_pack_path = fut_rp.result()

    outputs = {
        "as_of":        as_of,
        "brief":        brief_path,
        "risk_pack":    risk_pack_path,
        "charts":       chart_paths,
        "csv":          csv_path,
        "metrics_json": metrics_json_path,
    }

    logger.info("=" * 60)
    logger.info("Run complete.")
    for k, v in outputs.items():
        if isinstance(v, dict):
            for kk, vv in v.items():
                logger.info(f"  {k}.{kk:6s} → {vv}")
        else:
            logger.info(f"  {k:15s} → {v}")
    logger.info("=" * 60)
    return outputs



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="EU Cross-Commodity Risk Monitor")
    parser.add_argument("--days",   type=int, default=180,  help="Historical lookback in days")
    parser.add_argument("--no-ai",  action="store_true",    help="Skip AI narrative generation")
    args = parser.parse_args()

    outputs = run(data_days=args.days, use_ai=not args.no_ai)
    print(f"\n✓ Daily brief   → {outputs['brief']}")
    print(f"✓ Risk pack     → {outputs['risk_pack']}")
