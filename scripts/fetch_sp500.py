"""
fetch_sp500.py — S&P 500 batch DCF script

Fetches all S&P 500 tickers from Wikipedia, computes DCF intrinsic values
using the same logic as api_server.py and the pages' computeIV function
(docs/shared/model-comparison.js), and writes a static data.json snapshot to
docs/projects/screener/data.json.

Each record also carries what the stock page's model comparison cannot rebuild
from the rest of it: the normalized FCF base and the company's own market-history
multiples (the calculator gets both from the live API).

Usage:
    python scripts/fetch_sp500.py                 # process all ~500 tickers
    python scripts/fetch_sp500.py --limit 10      # process first 10 tickers (testing)
    python scripts/fetch_sp500.py --no-multiples  # leave out the market-history multiples
    python scripts/fetch_sp500.py --seed          # write empty seed file only
"""

import argparse
import json
import math
import os
import sys
import time
from datetime import datetime

import pandas as pd

# Add project root to sys.path so fetcher modules resolve correctly
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shared.fetchers import YahooFinanceFetcher, FinVizFetcher, market_multiples
from shared.dcf_rules import (MODEL_RULES, apply_growth_cap, base_not_rated_reason,
                              rate_result, sector_basis)

# ---------------------------------------------------------------------------
# Discount-rate lookup table (copied from api_server.py)
# ---------------------------------------------------------------------------

_DISCOUNT_TABLE_US = [
    (0.80, 5.15),
    (1.00, 5.89),
    (1.10, 6.26),
    (1.20, 6.63),
    (1.30, 7.00),
    (1.40, 7.37),
    (1.50, 7.74),
    (1.60, 8.11),
]


def beta_to_discount_rate(beta):
    """Return the closest US discount rate for a given beta. Default 6.00 when beta is None."""
    if beta is None:
        return 6.00
    return min(_DISCOUNT_TABLE_US, key=lambda row: abs(row[0] - beta))[1]


# ---------------------------------------------------------------------------
# DCF engine — must match the JS computeIV function exactly
# ---------------------------------------------------------------------------

def calculate_intrinsic_value(cash_flow_m, growth_1_5_pct, discount_rate_pct,
                               shares_millions, debt_m, cash_m):
    """
    Compute per-share intrinsic value using a 20-year DCF model.

    Matches computeIV in docs/shared/model-comparison.js exactly:
      - cumulative discount factor: prev_df / (1 + r)   NOT (1+r)**year
      - growth phases: years 1-5 = g1, years 6-10 = g2 (=g1/2), years 11-20 = g3 (=4%)
      - all monetary inputs in millions; result is per-share in USD

    Returns:
        (float, None)  on success
        (None, str)    on failure, with an error reason string
    """
    if cash_flow_m is None or shares_millions is None or shares_millions <= 0:
        return None, "missing_inputs"

    g1 = growth_1_5_pct / 100
    g2 = g1 / 2
    g3 = 0.04
    r = discount_rate_pct / 100

    prev_cf = cash_flow_m
    prev_df = 1.0
    total_pv = 0.0

    for yr in range(1, 21):
        g = g1 if yr <= 5 else (g2 if yr <= 10 else g3)
        proj = prev_cf * (1 + g)
        df = prev_df / (1 + r)
        total_pv += proj * df
        prev_cf = proj
        prev_df = df

    debt_adj = (debt_m or 0)
    cash_adj = (cash_m or 0)
    iv_per_share = (total_pv / shares_millions
                    - debt_adj / shares_millions
                    + cash_adj / shares_millions)
    return round(iv_per_share, 2), None


# ---------------------------------------------------------------------------
# One stock's valuation under the shared model rules
# ---------------------------------------------------------------------------

def value_stock(sector, method, ocf_m, fcf_m, ni_m, growth_applied_pct,
                discount_rate_pct, shares_millions, debt_m, cash_m,
                current_price, negative_earnings=False, industry=None):
    """Apply the sector basis, run the DCF and rate the result.

    `method` is the cash-flow method chosen for an ordinary company ('ocf' or
    'fcf'). Financials override it with net income and skip the debt and cash
    adjustment; REITs are not valued at all. A base the model cannot discount
    (negative, or a loss-maker's missing free cash flow) leaves the stock
    without a value, and not rated: see base_not_rated_reason() in
    shared/dcf_rules.py.

    Returns a dict with method, basis, intrinsic_value, discount_pct,
    valuation_label, rating and rating_reason.
    """
    basis = sector_basis(sector, industry)
    if basis == "earnings":
        method = "ni"
        base_m, debt_m, cash_m = ni_m, 0, 0
    else:
        base_m = fcf_m if method == "fcf" else ocf_m
    base_reason = base_not_rated_reason(basis, base_m, negative_earnings)

    intrinsic_value = None
    have_rates = growth_applied_pct is not None and discount_rate_pct is not None
    if basis != "not_rated" and have_rates and not base_reason:
        intrinsic_value, _ = calculate_intrinsic_value(
            base_m, growth_applied_pct, discount_rate_pct,
            shares_millions, debt_m, cash_m)

    discount_pct, valuation_label = compute_valuation_label(intrinsic_value, current_price)
    rating, rating_reason = rate_result(
        basis, intrinsic_value, current_price, industry, base_reason)

    return {
        "method": method,
        "basis": basis,
        "intrinsic_value": intrinsic_value,
        "discount_pct": discount_pct,
        "valuation_label": valuation_label,
        "rating": rating,
        "rating_reason": rating_reason,
    }


# ---------------------------------------------------------------------------
# Valuation label (per D-14)
# ---------------------------------------------------------------------------

def compute_valuation_label(intrinsic_value, current_price):
    """
    Derive discount_pct and a human-readable valuation label.

    Returns:
        (discount_pct: float, label: str)
        discount_pct can be negative (stock is trading above IV).
    """
    if intrinsic_value is None or intrinsic_value <= 0 or current_price is None:
        return None, "N/A"

    discount_pct = round((intrinsic_value - current_price) / intrinsic_value * 100, 2)

    if discount_pct > 30:
        label = "Highly Undervalued"
    elif discount_pct > 10:
        label = "Slightly Undervalued"
    elif discount_pct >= -10:
        label = "Fairly Valued"
    elif discount_pct >= -30:
        label = "Slightly Overvalued"
    else:
        label = "Highly Overvalued"

    return discount_pct, label


# ---------------------------------------------------------------------------
# Ticker fetcher
# ---------------------------------------------------------------------------

def choose_growth_rate(finviz_5y, yahoo_analyst, yahoo_cf, yahoo_eps):
    """Pick the Years 1-5 growth rate and record where it came from.

    Inputs are decimals (0.18 = 18%) or None; `yahoo_analyst` is the dict from
    YahooFinanceFetcher.get_analyst_growth_estimate(). Returns (pct, source).
    The calculator reads `source` from the nightly snapshot: it reuses the value
    only when it is "finviz_5y", because FinViz is not reachable from the live API.
    """
    if finviz_5y is not None:
        return round(finviz_5y * 100, 2), "finviz_5y"
    if yahoo_analyst is not None:
        return round(yahoo_analyst["rate"] * 100, 2), "yahoo_analyst"
    if yahoo_cf is not None:
        return round(yahoo_cf * 100, 2), "yahoo_cf_history"
    if yahoo_eps is not None:
        return round(yahoo_eps * 100, 2), "yahoo_eps_history"
    return 5.0, "default"


def fetch_sp500_tickers():
    """
    Fetch the current S&P 500 constituent list from Wikipedia.
    Searches for a column whose name contains 'symbol' or 'ticker'
    (case-insensitive) to survive Wikipedia table format changes.

    Returns a list of normalised ticker strings (e.g. 'BRK-B').
    """
    import io
    import requests as req_lib

    url = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
    # Wikipedia returns 403 for the default urllib user-agent; use a browser UA.
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        )
    }
    resp = req_lib.get(url, headers=headers, timeout=30)
    resp.raise_for_status()
    tables = pd.read_html(io.StringIO(resp.text))
    df = tables[0]

    # Find ticker column defensively
    ticker_col = None
    for col in df.columns:
        if "symbol" in col.lower() or "ticker" in col.lower():
            ticker_col = col
            break

    if ticker_col is None:
        raise ValueError(
            f"Could not find ticker column in Wikipedia table. "
            f"Columns found: {list(df.columns)}"
        )

    tickers = df[ticker_col].astype(str).tolist()
    # Normalise BRK.B -> BRK-B for Yahoo Finance compatibility
    return [t.replace(".", "-") for t in tickers]


# ---------------------------------------------------------------------------
# Per-ticker processing
# ---------------------------------------------------------------------------

def safe_float(value):
    """Return float or None; swallow non-numeric sentinels and NaN/Inf."""
    if value is None or value == "N/A":
        return None
    try:
        f = float(value)
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def to_millions(value):
    """Convert a raw value to millions, or None if unusable."""
    f = safe_float(value)
    if f is None:
        return None
    return f / 1_000_000


# The multiples need a ticker's monthly prices: the one Yahoo request this job
# makes beyond the statements. A missing price history is rare in the S&P 500
# (a company listed for under nine months), so this many in a row means Yahoo is
# refusing the request. The job then stops asking for the rest of the run rather
# than put at risk the statement requests every valuation rests on.
MULTIPLES_GIVE_UP_AFTER = 5

# What a record carries when the job did not ask for its multiples.
MULTIPLES_NOT_FETCHED = {"available": False, "reason": "not_fetched"}


def empty_record(ticker):
    """The record for a ticker nothing could be fetched for: every field, no data."""
    return {
        "ticker": ticker,
        "company_name": ticker,
        "sector": "N/A",
        "current_price": None,
        "intrinsic_value": None,
        "discount_pct": None,
        "method": "N/A",
        "valuation_label": "N/A",
        "industry": "N/A",
        "beta": None,
        "market_cap_m": None,
        "pe_ratio": None,
        "forward_pe": None,
        "eps_ttm": None,
        "forward_eps": None,
        "peg_ratio": None,
        "dividend_yield_pct": None,
        "wk52_high": None,
        "wk52_low": None,
        "book_value_per_share": None,
        "return_on_equity": None,
        "debt_to_equity": None,
        "revenue_per_share": None,
        "revenue_ttm_m": None,
        "shares_outstanding_m": None,
        "ocf_m": None,
        "fcf_m": None,
        "normalized_fcf_m": None,
        "ni_ttm_m": None,
        "ocf_basis": None,
        "ocf_period_end": None,
        "fcf_basis": None,
        "fcf_period_end": None,
        "ni_basis": None,
        "ni_period_end": None,
        "debt_m": None,
        "cash_m": None,
        "growth_1_5_pct": None,
        "growth_applied_pct": None,
        "growth_capped": False,
        "growth_source": None,
        "discount_rate_pct": None,
        "basis": None,
        "rating": "not_rated",
        "rating_reason": "no_data",
        "trends": None,
        "multiples": None,
    }


def process_ticker(ticker, index, total, fetch_multiples=True):
    """
    Fetch data for one ticker and return a dict matching the data.json schema.

    Fields returned:
        ticker, company_name, sector, current_price,
        intrinsic_value, discount_pct, method, valuation_label,
        plus enriched fields for the stock overview page.

    `fetch_multiples=False` leaves out the monthly-price request behind the
    market-history multiples; the record then says they were not fetched.
    """
    # ── Yahoo Finance ────────────────────────────────────────────────────────
    yf = YahooFinanceFetcher(ticker)
    if not yf.fetch_all_data():
        print(f"[{index}/{total}] {ticker}: fetch failed (Yahoo)")
        return empty_record(ticker)

    info = yf.info or {}

    company_name = info.get("longName") or info.get("shortName") or ticker
    sector = info.get("sector") or "N/A"

    current_price = safe_float(yf.get_last_price())

    shares_raw = yf.get_total_shares_outstanding()  # all share classes
    shares_millions = to_millions(shares_raw)

    # The three bases with the period each covers: one rule for all three, the
    # getter the live API reads (YahooFinanceFetcher.get_trailing_bases).
    bases = yf.get_trailing_bases()
    ocf_m = to_millions(bases["ocf"]["value"])
    ni_cont_ops_m = to_millions(bases["ni"]["value"])
    fcf_m = to_millions(bases["fcf"]["value"])

    def period(key, figure_m):
        """(basis, period end) of a base, or (None, None) when it has no figure."""
        if figure_m is None:
            return None, None
        return bases[key]["basis"], bases[key]["period_end"]

    ocf_basis, ocf_period_end = period("ocf", ocf_m)
    fcf_basis, fcf_period_end = period("fcf", fcf_m)
    ni_basis, ni_period_end = period("ni", ni_cont_ops_m)

    debt_raw = yf.get_total_debt()
    cash_raw = yf.get_cash_and_short_term_investments()
    debt_m = to_millions(debt_raw) if debt_raw not in (None, "N/A") else None
    cash_m = to_millions(cash_raw) if cash_raw not in (None, "N/A") else None

    growth_rates = yf.estimate_growth_rates()
    yf_growth_cf = safe_float(growth_rates.get("cash_flow_growth"))
    yf_growth_eps = safe_float(growth_rates.get("eps_growth"))
    yf_analyst = yf.get_analyst_growth_estimate()

    # Historical trend series for the Financial Trends charts
    try:
        trends = yf.get_financial_trends()
    except Exception as exc:
        print(f"[{index}/{total}] {ticker}: trend extraction failed — {exc}")
        trends = None

    # ── Model comparison on the stock page ───────────────────────────────────
    # Normalized FCF (TTM operating cash flow less average capital spending)
    # comes from statements already loaded above.
    normalized_fcf_m = None
    try:
        nfcf = yf.get_normalized_free_cash_flow()
        if nfcf:
            normalized_fcf_m = to_millions(nfcf["normalized_fcf"])
    except Exception as exc:
        print(f"[{index}/{total}] {ticker}: normalized FCF failed — {exc}")

    # What the market has typically paid for the company's earnings, sales and
    # book value. Same field, same rules as the live API's `multiples`.
    if fetch_multiples:
        multiples = market_multiples(
            yf, shares_raw, info.get("financialCurrency"), info.get("currency"))
    else:
        multiples = dict(MULTIPLES_NOT_FETCHED)

    beta = safe_float(info.get("beta"))

    # ── FinViz (optional — 5-year EPS growth estimate and beta) ──────────────
    # Reachable from GitHub Actions, where this script runs nightly. It is
    # blocked from the live API host, so the calculator reuses this value.
    finviz_growth_5y = None
    finviz_beta = None

    try:
        fv = FinVizFetcher(ticker)
        if fv.fetch_data():
            fv_growth = fv.get_growth_estimates()
            finviz_growth_5y = safe_float(
                fv_growth.get("EPS Growth Next 5 Years")
            )
            fv_val = fv.get_valuation_metrics()
            finviz_beta = safe_float(fv_val.get("Beta"))
    except Exception:
        pass  # falls back to Yahoo below

    # ── Method selection (mirrors api_server.py exactly) ────────────────────
    # ni_m is not used for method selection here; we only need ni_cont_ops_m
    negative_earnings = (
        (ni_cont_ops_m is not None and ni_cont_ops_m < 0)
    )

    ocf_inflated = (
        ocf_m is not None
        and ni_cont_ops_m is not None
        and ni_cont_ops_m > 0
        and ocf_m > 1.5 * ni_cont_ops_m
    )

    if negative_earnings:
        method = "fcf"
    elif ocf_inflated:
        method = "fcf"
    else:
        method = "ocf"

    # ── Growth rate priority ─────────────────────────────────────────────────
    # FinViz 5Y EPS estimate → Yahoo analyst estimate → Yahoo CF history
    # → Yahoo EPS history → 5% default
    growth_1_5_pct, growth_source = choose_growth_rate(
        finviz_growth_5y, yf_analyst, yf_growth_cf, yf_growth_eps
    )
    # growth_1_5_pct stays the source figure; the DCF uses the capped rate.
    growth_applied_pct, growth_capped = apply_growth_cap(growth_1_5_pct)

    # ── Discount rate ────────────────────────────────────────────────────────
    best_beta = finviz_beta if finviz_beta is not None else beta
    discount_rate_pct = beta_to_discount_rate(best_beta)

    # ── DCF calculation (sector basis + plausibility rating) ─────────────────
    valued = value_stock(
        sector=info.get("sector") or "N/A",
        industry=info.get("industry"),
        method=method,
        ocf_m=ocf_m, fcf_m=fcf_m, ni_m=ni_cont_ops_m,
        growth_applied_pct=growth_applied_pct,
        discount_rate_pct=discount_rate_pct,
        shares_millions=shares_millions,
        debt_m=debt_m, cash_m=cash_m,
        current_price=current_price,
        negative_earnings=negative_earnings,
    )
    method = valued["method"]
    intrinsic_value = valued["intrinsic_value"]
    discount_pct = valued["discount_pct"]
    valuation_label = valued["valuation_label"]

    # ── Enriched fields for stock overview page ──────────────────────────────
    industry = info.get("industry") or "N/A"
    market_cap_m = to_millions(info.get("marketCap"))
    pe_ratio = safe_float(info.get("trailingPE"))
    forward_pe = safe_float(info.get("forwardPE"))
    eps_ttm = safe_float(info.get("trailingEps"))
    forward_eps = safe_float(info.get("forwardEps"))
    peg_ratio = safe_float(info.get("pegRatio"))
    div_yield_raw = safe_float(info.get("dividendYield"))
    # yfinance (0.2.6x) already reports dividendYield in percent (0.38 = 0.38%).
    dividend_yield_pct = round(div_yield_raw, 4) if div_yield_raw is not None else None
    wk52_high = safe_float(info.get("fiftyTwoWeekHigh"))
    wk52_low = safe_float(info.get("fiftyTwoWeekLow"))
    book_value_per_share = safe_float(info.get("bookValue"))
    return_on_equity = safe_float(info.get("returnOnEquity"))
    debt_to_equity = safe_float(info.get("debtToEquity"))
    revenue_per_share = safe_float(info.get("revenuePerShare"))
    revenue_ttm_m = to_millions(info.get("totalRevenue"))

    result_str = (
        f"IV={intrinsic_value}, label={valuation_label}"
        if intrinsic_value is not None
        else "IV=N/A"
    )
    print(f"[{index}/{total}] {ticker}: {result_str}")

    return {
        "ticker": ticker,
        "company_name": company_name,
        "sector": sector,
        "current_price": current_price,
        "intrinsic_value": intrinsic_value,
        "discount_pct": discount_pct,
        "method": method,
        "valuation_label": valuation_label,
        "industry": industry,
        "beta": best_beta,
        "market_cap_m": market_cap_m,
        "pe_ratio": pe_ratio,
        "forward_pe": forward_pe,
        "eps_ttm": eps_ttm,
        "forward_eps": forward_eps,
        "peg_ratio": peg_ratio,
        "dividend_yield_pct": dividend_yield_pct,
        "wk52_high": wk52_high,
        "wk52_low": wk52_low,
        "book_value_per_share": book_value_per_share,
        "return_on_equity": return_on_equity,
        "debt_to_equity": debt_to_equity,
        "revenue_per_share": revenue_per_share,
        "revenue_ttm_m": revenue_ttm_m,
        "shares_outstanding_m": shares_millions,
        "ocf_m": ocf_m,
        "fcf_m": fcf_m,
        "normalized_fcf_m": normalized_fcf_m,
        # ni_ttm_m keeps its name; ni_basis says when it is a fiscal year
        "ni_ttm_m": ni_cont_ops_m,
        "ocf_basis": ocf_basis,
        "ocf_period_end": ocf_period_end,
        "fcf_basis": fcf_basis,
        "fcf_period_end": fcf_period_end,
        "ni_basis": ni_basis,
        "ni_period_end": ni_period_end,
        "debt_m": debt_m,
        "cash_m": cash_m,
        "growth_1_5_pct": growth_1_5_pct,
        "growth_applied_pct": growth_applied_pct,
        "growth_capped": growth_capped,
        "growth_source": growth_source,
        "discount_rate_pct": discount_rate_pct,
        "basis": valued["basis"],
        "rating": valued["rating"],
        "rating_reason": valued["rating_reason"],
        "trends": trends,
        "multiples": multiples,
    }


def process_all(tickers, fetch_multiples=True, pause_s=0.5):
    """Run `process_ticker` over every ticker in turn and return the records.

    A ticker that raises gets an empty record, so one bad company cannot stop
    the run. The market-history multiples are dropped for the rest of the run
    once `MULTIPLES_GIVE_UP_AFTER` tickers in a row came back with no price
    history; those tickers' records are marked "not fetched" too, because the
    request was refused, not answered.
    """
    total = len(tickers)
    stocks = []
    refused = []        # records in the current unbroken run of missing price histories

    for i, ticker in enumerate(tickers, start=1):
        try:
            record = process_ticker(ticker, i, total, fetch_multiples=fetch_multiples)
        except Exception as exc:
            print(f"[{i}/{total}] {ticker}: unexpected error — {exc}")
            record = empty_record(ticker)

        multiples = record.get("multiples")
        if fetch_multiples and multiples:
            if multiples.get("available"):
                refused = []
            elif multiples.get("reason") == "history":
                refused.append(record)
            if len(refused) >= MULTIPLES_GIVE_UP_AFTER:
                fetch_multiples = False
                for earlier in refused:
                    earlier["multiples"] = dict(MULTIPLES_NOT_FETCHED)
                print(f"[{i}/{total}] no price history for {len(refused)} tickers in a row: "
                      "market-history multiples are skipped for the rest of this run")

        stocks.append(record)

        # Rate limiting — avoid Yahoo Finance 429 errors
        if i < total:
            time.sleep(pause_s)

    return stocks


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Fetch S&P 500 data and compute DCF intrinsic values."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        metavar="N",
        help="Process only the first N tickers (for local testing).",
    )
    parser.add_argument(
        "--seed",
        action="store_true",
        help="Write an empty seed data.json and exit immediately.",
    )
    parser.add_argument(
        "--no-multiples",
        action="store_true",
        help="Leave out the market-history multiples (one fewer Yahoo request per ticker).",
    )
    args = parser.parse_args()

    # Determine output path relative to project root
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    output_dir = os.path.join(project_root, "docs", "projects", "screener")
    output_path = os.path.join(output_dir, "data.json")

    os.makedirs(output_dir, exist_ok=True)

    if args.seed:
        seed_data = {"updated_at": None, "stocks": []}
        with open(output_path, "w", encoding="utf-8") as f:
            json.dump(seed_data, f, indent=2)
        print(f"Seed data.json written to {output_path}")
        return

    # Preserve moat fields from the existing screener data before overwriting
    existing_moat = {}
    if os.path.exists(output_path):
        try:
            with open(output_path, encoding="utf-8") as f:
                existing = json.load(f)
            existing_moat = {
                s["ticker"]: {"moat": s.get("moat"), "moat_score": s.get("moat_score")}
                for s in existing.get("stocks", [])
                if s.get("moat") is not None or s.get("moat_score") is not None
            }
        except Exception:
            pass

    # Fetch ticker list
    print("Fetching S&P 500 ticker list from Wikipedia...")
    tickers = fetch_sp500_tickers()
    print(f"Found {len(tickers)} tickers.")

    if args.limit is not None:
        tickers = tickers[: args.limit]
        print(f"Limiting to first {len(tickers)} tickers.")

    stocks = process_all(tickers, fetch_multiples=not args.no_multiples)

    for record in stocks:
        if record["ticker"] in existing_moat:
            record["moat"]       = existing_moat[record["ticker"]]["moat"]
            record["moat_score"] = existing_moat[record["ticker"]]["moat_score"]

    updated_at = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    output = {"updated_at": updated_at, "model": MODEL_RULES, "stocks": stocks}

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2)

    # Slim calculator cache — all DCF inputs, no trend arrays, keyed by ticker
    calc_fields = (
        "company_name", "sector", "industry", "current_price",
        "ocf_m", "fcf_m", "ni_ttm_m", "debt_m", "cash_m",
        "ocf_basis", "ocf_period_end", "fcf_basis", "fcf_period_end",
        "ni_basis", "ni_period_end",
        "shares_outstanding_m", "beta", "growth_1_5_pct",
        "growth_source", "discount_rate_pct", "method", "basis",
    )
    calc_cache = {
        "updated_at": updated_at,
        "model": MODEL_RULES,
        "stocks": {
            s["ticker"]: {k: s.get(k) for k in calc_fields}
            for s in stocks
        },
    }
    calc_cache_path = os.path.join(output_dir, "calculator_cache.json")
    with open(calc_cache_path, "w", encoding="utf-8") as f:
        json.dump(calc_cache, f, separators=(",", ":"))

    with_multiples = sum(1 for s in stocks if (s.get("multiples") or {}).get("available"))
    print(f"\nDone. {len(stocks)} stocks written to {output_path}")
    print(f"Market-history multiples: {with_multiples} of {len(stocks)} stocks")
    print(f"Calculator cache written to {calc_cache_path}")
    print(f"updated_at: {updated_at}")


if __name__ == "__main__":
    main()
