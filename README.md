# EU Cross-Commodity Risk Monitor
### Gas + Carbon → Power Curve

**Author:** Russell Isaiah Hadiputra  ·  russell.hadiputra25@imperial.ac.uk

---

## What it does

Pulls European gas, carbon, coal, and crude data each morning and produces a desk-ready brief on where DA-to-forward power curve risk sits. Takes under 60 seconds end-to-end. Everything runs in parallel — data fetch, chart generation, and PDF assembly are all concurrent.

---

## Outputs

| File | What it is |
|------|------------|
| `output/EU_Cross_Commodity_Risk_Pack_YYYY-MM-DD.pdf` | 3-page structured desk note |
| `output/briefs/daily_brief_YYYY-MM-DD.pdf` | Shorter AI-narrative brief |
| `output/charts/chart1_cross_commodity_YYYY-MM-DD.png` | 4-panel cross-commodity dashboard |
| `output/charts/chart2_spreads_YYYY-MM-DD.png` | Spread decomposition — CSS, CDS, switching EUA |
| `output/metrics_YYYY-MM-DD.csv` | Master dataset (all derived columns) |
| `output/metrics_summary_YYYY-MM-DD.json` | 9-metric signal snapshot |
| `output/briefs/ai_log_YYYY-MM-DD.json` | Full AI prompt + completion log |

---

## Getting started

```bash
pip install -r requirements.txt

# No API key — runs with rule-based fallback narrative
python monitor.py --no-ai

# With AI narrative (Claude Haiku)
export ANTHROPIC_API_KEY=sk-ant-...
python monitor.py

# Shorter lookback window
python monitor.py --days 90

# Build the risk pack PDF separately from existing output
python build_desk_note.py
```

---

## Project layout

```
eu_power_risk_monitor/
├── monitor.py              ← entry point; run this daily
├── data_fetcher.py         ← 6 data sources fetched in parallel; all derived columns
├── metrics_engine.py       ← 9 metrics with z-scores and BULL/BEAR/NEUTRAL signals
├── chart_generator.py      ← 2 charts rendered in parallel (matplotlib Agg)
├── ai_narrator.py          ← Claude API call with structured prompt + completion logging
├── build_desk_note.py      ← 3-page PDF builder (reportlab); also builds daily brief PDF
├── requirements.txt
└── output/
    ├── charts/
    └── briefs/
```

---

## The 9 monitor metrics

| # | Metric | Unit | Why it matters |
|---|--------|------|----------------|
| 1 | **TTF M+1** | EUR/MWh | Gas cost floor under the power curve; direct CCGT SRMC input |
| 2 | **EU Gas Storage Fill** | % working vol. | Low fill pressures TTF via inject demand through summer |
| 3 | **EUA Front-Month** | EUR/tCO₂ | High carbon squeezes coal economics and shifts the marginal setter to gas |
| 4 | **Clean Spark Spread (DE CCGT 58%)** | EUR/MWh | Gas peaker margin — tells you who's setting the price |
| 5 | **Clean Dark Spread (DE Hard Coal 38%)** | EUR/MWh | Coal margin; EUA is increasingly the thing closing this |
| 6 | **Gas–Coal Switching EUA** | EUR/tCO₂ | The carbon price at which gas beats coal all-in |
| 7 | **TTF–EUA 20d Correlation** | ρ | Regime flag: high ρ = supply shock; negative = policy-driven move |
| 8 | **API2 Coal Price** *(live)* | EUR/t | Direct input to CDS and coal SRMC — now tracked daily via MTF=F |
| 9 | **Brent M1 + Brent/TTF Ratio** *(live)* | USD/bbl | Energy complex tightness; ratio >1.3 = oil expensive vs gas = LNG repricing risk |

Metrics 8 and 9 were added after reviewing the Hormuz closure environment (Apr 2026), where elevated Brent and coal prices are materially shifting the SRMC stack and LNG arbitrage flows.

---

## Data sources

| Source | Ticker / API | What | Access |
|--------|-------------|------|--------|
| **GIE AGSI+** | `agsi.gie.eu/api` | EU gas storage fill % | Free, no key |
| **Yahoo Finance** | `TTF=F` | TTF front-month gas proxy | Free via yfinance |
| **Yahoo Finance** | `BZ=F` | ICE Brent crude front-month | Free via yfinance |
| **Yahoo Finance** | `MTF=F` + `EURUSD=X` | API2 Rotterdam coal (converted to EUR/t) | Free via yfinance |
| **ICE Carbon Futures** | — | EUA C1 price | Premium feed — code uses synthetic anchor |
| **ENTSO-E Transparency** | — | German DA power | Free API key at `transparency.entsoe.eu` |

If any live feed fails (network, empty ticker, etc.), the pipeline falls back to a synthetic series anchored to confirmed public levels and logs a warning. The run never aborts on a data fetch failure.

---

## Pipeline & parallelism

```
Step 1  Data fetch       6 sources → ThreadPoolExecutor(6)     ~15s
Step 2  Metrics          9 signals + z-scores computed          <1s
Step 3+4 Charts + AI     parallel → ThreadPoolExecutor(2)       ~20s
Step 5  PDFs             2 PDFs → ThreadPoolExecutor(2)         ~10s
                                                          Total: <60s
```

Charts use matplotlib's Agg backend with independent figure objects, so parallel rendering is safe.

---

## AI narrative

`ai_narrator.py` calls `claude-haiku-4-5-20251001` with:
- A versioned system prompt defining the analyst persona and output schema
- A structured metrics block with all 9 signals, z-scores, and raw values
- Market context: storage deficit, Hormuz backdrop, MSR timeline, coal/Brent levels

The model returns a single JSON object containing both the brief and the structured risk pack sections in one call (no round trips).

Every run saves the full prompt + completion to `output/briefs/ai_log_YYYY-MM-DD.json`. To tune the narrative, edit `SYSTEM_PROMPT` and `USER_TEMPLATE` in `ai_narrator.py`.

---

## Current market view (as of 08 Apr 2026)

- **Spot (bearish):** Spring renewables suppressing DA. CSS −€32, CDS −€20 — no thermal margin at spot.
- **Curve (neutral-to-bullish):** Storage 12.9pp below year-ago requires above-average summer injection → structural TTF floor. EUA tightening (supply cut + MSR restart) mechanically lifts the winter power floor via coal displacement. API2 coal elevated at ~€105/t + Brent at ~$128/bbl → SRMC stack shifted up, no room for power to fall far.
- **Brent/TTF ratio ~1.5x** — oil is pricing in more Hormuz stress than gas currently reflects. LNG repricing risk if TTF catches up.
- **Key risks:** Hormuz reopening or Iran ceasefire = primary bear tail. Extended closure + cold autumn = primary bull tail.
- **Trade:** Buy Cal-27 DE baseload dips (target €105–110).

---

## Scheduling

```bash
# Monday–Friday at 08:00 CET
0 8 * * 1-5 cd /path/to/eu_power_risk_monitor && ANTHROPIC_API_KEY=sk-ant-... python monitor.py >> logs/monitor.log 2>&1
```

---

*Internal use only. Not investment advice.*
