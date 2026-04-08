"""
ai_narrator.py
--------------
Calls the Anthropic Claude API (claude-haiku-4-5) in a single request to produce:

  1. brief      — 350-500 word desk brief for the daily_brief PDF
  2. risk_pack  — structured section dict for the EU_Cross_Commodity_Risk_Pack PDF

Claude writes all prose from scratch on every run using the live metrics snapshot.
The JSON schema defines structure only; every word of analysis is model-generated.

All 9 monitor metrics are injected into the prompt, including:
  - TTF M+1, EU Storage, EUA, CSS, CDS, Switching EUA, TTF-EUA corr (original 7)
  - API2 Coal price (live EUR/t via MTF=F / yfinance)        — metric 8
  - Brent M1 + Brent/TTF energy ratio (live via BZ=F)        — metric 9

Every run logs the full prompt + completion to:
  output/briefs/ai_log_YYYY-MM-DD.json

To iterate on prompt quality: edit SYSTEM_PROMPT and USER_TEMPLATE below.

Author : Russell Isaiah Hadiputra  |  russell.hadiputra25@imperial.ac.uk
"""

import json
import logging
import os
import re
from datetime import datetime, timezone
from typing import Dict, Any, Tuple

import pandas as pd
import anthropic

from data_fetcher import (
    COAL_API2_EUR_T, COAL_CALORIFIC_GJ, COAL_EFFICIENCY,
    CCGT_EFFICIENCY, GAS_CARBON_INTENSITY, COAL_CARBON_INTENSITY, VOM,
)
from metrics_engine import EUA_2026_SUPPLY_CUT_PCT, MSR_RESTART_DATE

logger = logging.getLogger(__name__)

# ─── System prompt ─────────────────────────────────────────────────────────────
# Claude writes all prose from scratch on every run.
# The JSON schema defines structure; every value is generated from today's data.

SYSTEM_PROMPT = """You are a senior European energy trading analyst at a commodity trading house.

Your task: given today's live market metrics snapshot, produce a complete JSON object
containing two outputs — a concise daily brief AND a structured risk pack.

OUTPUT FORMAT — respond with ONLY a valid JSON object, no markdown fences, no preamble:

{
  "brief": "<350-500 word prose brief. Numbered sections: (1) Today's View [2 sentences], (2) Gas, (3) Carbon, (4) Power Curve, (5) Risks & Tail Scenarios. End with: Desk Bias: [BULL/BEAR/NEUTRAL] on [Cal-26/Cal-27 DE baseload] | Risk: [single biggest risk].>",

  "risk_pack": {
    "today_view_signal": "<BULL, BEAR, or NEUTRAL>",
    "today_view_body": "<2 sentences. Direct thesis statement grounded in today's metrics.>",

    "gas_ttf": "<1-2 paragraphs. TTF price level vs SMA, curve structure (contango/backwardation), injection-season demand, 52-week range context. Quote exact values.>",
    "gas_storage": "<1-2 paragraphs. EU storage fill% vs year-ago and 5yr average, injection pace required to hit 80% Nov target, structural tightness signal.>",
    "gas_supply": "<1 paragraph. Supply risk catalogue: Hormuz/LNG/pipeline, upside and downside tails. Be specific to current geopolitical state.>",

    "carbon_price": "<1-2 paragraphs. EUA price level, recent dynamics, z-score context, fuel-switching signal vs switching EUA level.>",
    "carbon_policy_bullets": ["<bullet>", "<bullet>", "<bullet>", "<bullet>"],
    "carbon_bottom_line": "<1 sentence. Net EUA conviction given supply/policy balance.>",

    "power_spot": "<1-2 paragraphs. DE DA power level, marginal setter (gas vs coal vs renewables), CSS/CDS vs SRMC stack, spot market regime.>",
    "power_forward_intro": "<1 sentence. Introduce the forward curve logic chain.>",
    "power_forward_bullets": ["<logic chain point>", "<logic chain point>", "<logic chain point>", "<logic chain point>"],
    "power_risks": ["<risk>", "<risk>", "<risk>", "<risk>"],

    "desk_bias": "<BULL/BEAR/NEUTRAL  |  trade recommendation on Cal-26/Cal-27 DE baseload with indicative level>",
    "key_risk": "<Single biggest risk to the thesis in one sentence.>",
    "signal_text": "<e.g. '2 BULL / 4 BEAR on spot metrics · BULL structural on 12m curve'>"
  }
}

WRITING RULES (apply to all fields):
- Every claim must be grounded in the numbers provided. Quote exact metric values.
- Use precise trading language: backwardation, clean spark spread, marginal setter,
  inject demand, gas floor, EUA switching level, etc.
- Be direct. No hedging, no generic statements. State what the data says.
- carbon_policy_bullets and power_forward_bullets must be strings (not objects).
- Output valid JSON only. Escape any special characters inside strings.
"""

# ─── User prompt template ──────────────────────────────────────────────────────
# This is the data wrapper — structure only; Claude writes all analysis fresh.

USER_TEMPLATE = """Generate today's brief and risk pack for {as_of}.

LIVE METRICS SNAPSHOT:
{metrics_block}

MARKET CONTEXT (quote these numbers in your analysis):
TTF M+1:           {ttf_val:.1f} EUR/MWh  ({ttf_sma_rel} 20d SMA)  52w range: {ttf_52w_low:.1f}–{ttf_52w_high:.1f}
{ttf_spike_line}EU Storage:        {fill_pct:.1f}% full  |  Year-ago: {storage_year_ago:.0f}%  |  5yr avg: {storage_5yr_avg:.0f}%  |  Delta vs y/ago: {fill_vs_yago:+.1f}pp
EUA:               {eua_val:.0f} EUR/t  |  2026 supply -{eua_supply_cut:.0f}% YoY  |  MSR restart: {msr_month}
API2 Coal:         {coal_val:.1f} EUR/t  (live; direct input to CDS and coal SRMC)
Gas SRMC (CCGT):   {gas_srmc:.1f} EUR/MWh  |  Coal SRMC: {coal_srmc:.1f} EUR/MWh
DE DA Power:       {power_val:.1f} EUR/MWh
CSS:               {css:.1f} EUR/MWh  |  CDS: {cds:.1f} EUR/MWh
Switching EUA:     {sw_eua:.1f} EUR/t  |  EUA gap to switch: {eua_gap:+.1f} EUR/t
TTF–EUA 20d corr:  {corr:.2f}
Brent M1:          {brent_val:.1f} USD/bbl  |  Brent/TTF energy ratio: {brent_ttf_ratio}  (>1.3 = oil expensive vs gas)
Overall signal:    {overall_signal}  ({bull_count} BULL / {bear_count} BEAR metrics)

Output the JSON object now.
"""


# ─── Helpers ───────────────────────────────────────────────────────────────────

def _format_metrics_block(summary: Dict[str, Any]) -> str:
    lines = []
    for m in summary["metrics"].values():
        z = f"  z={m['z_score']:+.2f}" if m.get("z_score") else ""
        lines.append(
            f"  [{m['signal']:7s}] {m['label']:35s} = {m['value']} {m['unit']}{z}"
        )
    return "\n".join(lines)


def _strip_fences(text: str) -> str:
    """Strip markdown code fences if Claude wraps the JSON."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _build_user_msg(summary: Dict[str, Any]) -> str:
    m = summary["metrics"]

    ttf_val   = m["ttf_m1_price"]["value"]
    eua_val   = m["eua_price"]["value"]
    # Use live coal price from metric 8 if available, fall back to constant
    coal_eur_t = m.get("api2_coal_price", {}).get("value", COAL_API2_EUR_T)
    coal_fuel  = (coal_eur_t / COAL_CALORIFIC_GJ) * (3.6 / COAL_EFFICIENCY)
    gas_srmc   = ttf_val / CCGT_EFFICIENCY + eua_val * GAS_CARBON_INTENSITY + VOM
    coal_srmc  = coal_fuel + eua_val * COAL_CARBON_INTENSITY + VOM
    power_val  = gas_srmc + m["clean_spark_spread"]["value"]
    # Brent / ratio from metric 9
    brent_val      = m.get("brent_m1", {}).get("value", 85.0)
    brent_ttf_ratio = m.get("brent_m1", {}).get("brent_ttf_ratio", "n/a")

    ttf_52w_high = summary.get("ttf_52w_high", ttf_val)
    ttf_52w_low  = summary.get("ttf_52w_low",  ttf_val)
    ttf_90d_high = summary.get("ttf_90d_high", ttf_val)
    ttf_peak_dt  = summary.get("ttf_90d_high_date", "")

    if (ttf_90d_high - ttf_val) / max(ttf_val, 1) > 0.10:
        ttf_spike_line = (
            f"TTF 90d peak:      €{ttf_90d_high:.0f} on {ttf_peak_dt}"
            f" (pulled back {(ttf_90d_high - ttf_val)/ttf_90d_high*100:.0f}%)\n"
        )
    else:
        ttf_spike_line = ""

    fill_pct     = m["storage_fill"]["value"]
    fill_vs_yago = m["storage_fill"].get("vs_year_ago", 0.0)

    return USER_TEMPLATE.format(
        as_of            = summary["as_of"],
        metrics_block    = _format_metrics_block(summary),
        ttf_val          = ttf_val,
        ttf_sma_rel      = "above" if m["ttf_m1_price"].get("above_sma20") else "below",
        ttf_52w_high     = ttf_52w_high,
        ttf_52w_low      = ttf_52w_low,
        ttf_spike_line   = ttf_spike_line,
        fill_pct         = fill_pct,
        storage_year_ago = summary.get("storage_year_ago", 52.0),
        storage_5yr_avg  = summary.get("storage_5yr_avg", 38.5),
        fill_vs_yago     = fill_vs_yago,
        eua_val          = eua_val,
        eua_supply_cut   = summary.get("eua_supply_cut_pct", EUA_2026_SUPPLY_CUT_PCT),
        msr_month        = pd.Timestamp(MSR_RESTART_DATE).strftime("%b-%Y"),
        gas_srmc         = gas_srmc,
        coal_srmc        = coal_srmc,
        css              = m["clean_spark_spread"]["value"],
        cds              = m["clean_dark_spread"]["value"],
        sw_eua           = m["switching_eua"]["value"],
        eua_gap          = m["switching_eua"]["eua_gap_to_switch"],
        corr             = m["ttf_eua_corr"]["value"],
        overall_signal   = summary["overall_signal"],
        bull_count       = summary["bull_count"],
        bear_count       = summary["bear_count"],
        power_val        = power_val,
        coal_val         = coal_eur_t,
        brent_val        = brent_val,
        brent_ttf_ratio  = brent_ttf_ratio,
    )


# ─── Fallback (no API key / API failure) ──────────────────────────────────────

def _fallback_output(summary: Dict[str, Any]) -> Tuple[str, dict]:
    """Rule-based fallback returning (brief_text, sections_dict)."""
    m   = summary["metrics"]
    sig = summary["overall_signal"]
    ttf = m["ttf_m1_price"]["value"]
    eua = m["eua_price"]["value"]
    css = m["clean_spark_spread"]["value"]
    cds = m["clean_dark_spread"]["value"]
    fill= m["storage_fill"]["value"]
    sw  = m["switching_eua"]
    corr= m["ttf_eua_corr"]["value"]
    as_of = summary["as_of"]

    coal_eur_t = m.get("api2_coal_price", {}).get("value", COAL_API2_EUR_T)
    coal_fuel  = (coal_eur_t / COAL_CALORIFIC_GJ) * (3.6 / COAL_EFFICIENCY)
    gas_srmc   = ttf / CCGT_EFFICIENCY + eua * GAS_CARBON_INTENSITY + VOM
    coal_srmc  = coal_fuel + eua * COAL_CARBON_INTENSITY + VOM

    bias = ("BULL on Cal-27 DE baseload" if sig == "BULL" else
            "BEAR on Cal-27 DE baseload" if sig == "BEAR" else
            "NEUTRAL — monitor for inflection")

    brief = (
        f"**1. TODAY'S VIEW** — {as_of}\n"
        f"Monitor signal: **{sig}** ({summary['bull_count']} BULL / {summary['bear_count']} BEAR). "
        f"TTF at €{ttf}/MWh, EUA at €{eua}/t; power curve shaped by storage deficit and carbon structure.\n\n"
        f"**2. GAS**\n"
        f"TTF M+1 {ttf:.1f} EUR/MWh ({m['ttf_m1_price']['signal']}). "
        f"EU storage {fill:.1f}% ({m['storage_fill'].get('vs_year_ago', 0):+.1f}pp vs year-ago). "
        f"Above-average injection pace required to reach 80% EU target.\n\n"
        f"**3. CARBON**\n"
        f"EUA {eua:.0f} EUR/t ({m['eua_price']['signal']}). "
        f"Switching level {sw['value']:.0f} EUR/t; gap {sw['eua_gap_to_switch']:+.0f} EUR/t. "
        f"TTF–EUA correlation {corr:.2f}.\n\n"
        f"**4. POWER CURVE**\n"
        f"CSS {css:+.1f} EUR/MWh; CDS {cds:+.1f} EUR/MWh. "
        f"Gas SRMC {gas_srmc:.1f}, Coal SRMC {coal_srmc:.1f} EUR/MWh.\n\n"
        f"**5. RISKS**\n"
        f"Upside: supply disruption escalation, cold snap. "
        f"Downside: peace deal, LNG oversupply.\n\n"
        f"**Desk Bias:** {bias}\n"
        f"**Risk:** Supply-disruption tail remains primary upside risk.\n"
    )

    sections = {
        "today_view_signal": sig,
        "today_view_body": (
            f"Monitor signal {sig} with {summary['bull_count']} BULL and "
            f"{summary['bear_count']} BEAR metrics. TTF at €{ttf}/MWh; "
            f"EUA at €{eua}/t; storage {fill:.1f}% full."
        ),
        "gas_ttf": (
            f"TTF M+1 at {ttf:.1f} EUR/MWh, signal {m['ttf_m1_price']['signal']} "
            f"(z={m['ttf_m1_price']['z_score']:+.2f}). "
            f"52-week range {summary.get('ttf_52w_low', ttf):.1f}–{summary.get('ttf_52w_high', ttf):.1f} EUR/MWh."
        ),
        "gas_storage": (
            f"EU storage at {fill:.1f}% fill, {m['storage_fill'].get('vs_year_ago', 0):+.1f}pp vs year-ago "
            f"and {m['storage_fill'].get('vs_5yr_avg', 0):+.1f}pp vs 5-year average. "
            f"Above-average injection pace required to reach 80% EU regulation target by November."
        ),
        "gas_supply": (
            "Supply risks remain two-sided: Hormuz disruption and pipeline curtailments "
            "represent material upside tails; US LNG ramp and potential peace deal are key downside risks."
        ),
        "carbon_price": (
            f"EUA at {eua:.0f} EUR/t ({m['eua_price']['signal']}, z={m['eua_price']['z_score']:+.2f}). "
            f"Gas–coal switching level at {sw['value']:.0f} EUR/t; "
            f"actual EUA {sw['eua_gap_to_switch']:+.0f} EUR/t {'above' if sw['eua_gap_to_switch'] > 0 else 'below'} switch."
        ),
        "carbon_policy_bullets": [
            f"2026 EUA auction supply -{EUA_2026_SUPPLY_CUT_PCT:.0f}% YoY under EU ETS cap tightening",
            f"MSR injections restart {pd.Timestamp(MSR_RESTART_DATE).strftime('%B %Y')} — reduces secondary supply",
            "ETS2 delayed to 2028 — near-term demand overhang reduced",
            "Fuel switching already above threshold: EUA structurally supportive of gas-on-margin",
        ],
        "carbon_bottom_line": (
            f"EUA structurally supported by supply cuts; {'coal displacement confirmed' if sw['eua_gap_to_switch'] > 0 else 'watch switching level for regime shift'}."
        ),
        "power_spot": (
            f"DE DA power at {gas_srmc + css:.1f} EUR/MWh. CSS {css:+.1f}, CDS {cds:+.1f} EUR/MWh. "
            f"Gas SRMC {gas_srmc:.1f} vs coal SRMC {coal_srmc:.1f}; "
            f"{'gas peakers uneconomic at spot — renewables/coal on margin' if css < 0 else 'gas competitive at spot'}."
        ),
        "power_forward_intro": "The forward curve bull case rests on a compounding logic chain from gas tightness through carbon into power.",
        "power_forward_bullets": [
            f"Storage deficit ({fill:.1f}% vs {summary.get('storage_year_ago', 52.0):.0f}% year-ago) requires above-average summer injection",
            f"Elevated injection demand supports TTF M+1 floor through Sep",
            f"EUA above switching level ({sw['value']:.0f} EUR/t) keeps gas as marginal setter in winter",
            "Winter gas-on-margin re-prices Cal-27 DE baseload upward",
        ],
        "power_risks": [
            "Iran ceasefire / Russian supply return → TTF collapse → power curve repricing",
            "US LNG wave accelerates 2026 deliveries → European storage oversupply",
            "Warm autumn → low heating demand → storage fills early → winter premium unwinds",
            "EUA policy reversal (ETS2 delay extension, MSR cancellation) → carbon selloff",
        ],
        "desk_bias": f"{sig}  |  Cal-27 DE baseload",
        "key_risk": "Supply-disruption tail — Hormuz and Russian flow resumption remain primary upside and downside risks respectively.",
        "signal_text": (
            f"{summary['bull_count']} BULL / {summary['bear_count']} BEAR on spot metrics"
        ),
    }

    return brief, sections


# ─── Main entry point ──────────────────────────────────────────────────────────

def generate_narrative(summary: Dict[str, Any], log_dir: str) -> Tuple[str, dict]:
    """
    Call Claude to produce the brief (prose) and risk_pack (structured sections).
    Both are written from scratch on every call — no fixed wording, only structure.

    Returns (brief_text: str, sections: dict).
    Logs full prompt + completion to log_dir/ai_log_YYYY-MM-DD.json.
    """
    os.makedirs(log_dir, exist_ok=True)
    as_of    = summary["as_of"]
    user_msg = _build_user_msg(summary)

    log_record = {
        "as_of":         as_of,
        "model":         "claude-haiku-4-5-20251001",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "system_prompt": SYSTEM_PROMPT,
        "user_prompt":   user_msg,
        "completion":    None,
        "input_tokens":  None,
        "output_tokens": None,
        "error":         None,
    }

    logger.info(f"Calling Claude for brief + risk pack ({as_of}) ...")

    try:
        client   = anthropic.Anthropic()
        response = client.messages.create(
            model      = "claude-haiku-4-5-20251001",
            max_tokens = 1800,
            system     = SYSTEM_PROMPT,
            messages   = [{"role": "user", "content": user_msg}],
        )

        raw_text = response.content[0].text.strip()
        log_record["completion"]    = raw_text
        log_record["input_tokens"]  = response.usage.input_tokens
        log_record["output_tokens"] = response.usage.output_tokens

        logger.info(
            f"Claude response: {response.usage.input_tokens} in / "
            f"{response.usage.output_tokens} out tokens"
        )

        parsed   = json.loads(_strip_fences(raw_text))
        brief    = parsed["brief"].strip()
        sections = parsed["risk_pack"]

    except json.JSONDecodeError as exc:
        logger.error(f"Claude returned invalid JSON: {exc} — using fallback")
        log_record["error"] = f"JSONDecodeError: {exc}"
        brief, sections = _fallback_output(summary)

    except Exception as exc:
        logger.error(f"Claude API call failed: {exc} — using fallback")
        log_record["error"] = str(exc)
        brief, sections = _fallback_output(summary)

    # ── Write AI log ──────────────────────────────────────────────────────────
    log_path = os.path.join(log_dir, f"ai_log_{as_of}.json")
    with open(log_path, "w", encoding="utf-8") as f:
        json.dump(log_record, f, indent=2, ensure_ascii=False)
    logger.info(f"AI log → {log_path}")

    return brief, sections
