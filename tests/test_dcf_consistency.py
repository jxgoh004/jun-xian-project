"""The DCF exists twice: Python for the nightly screener, JavaScript for the
pages (docs/shared/model-comparison.js, loaded by the calculator and by the
screener's stock page). These tests keep the two copies and the shared growth
cap in step (no network)."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.fetch_sp500 import calculate_intrinsic_value
from shared.dcf_rules import GROWTH_CAP_PCT, MODEL_RULES, apply_growth_cap

ROOT = Path(__file__).resolve().parents[1]
CALCULATOR = ROOT / "docs" / "projects" / "calculator" / "index.html"
PAGE_MODELS = ROOT / "docs" / "shared" / "model-comparison.js"

# (cash flow $M, growth 1-5 %, discount rate %, shares M, debt $M, cash $M)
CASES = [
    (195878.0, 19.78, 5.89, 7426.1946, 35481.0, 64294.0),   # large, net cash
    (304.979, 25.0, 6.63, 235.696543, 9749.592, 8257.468),  # at the cap, net debt
    (3629.0, -12.5, 8.11, 516.73, 14997.0, 5145.0),         # shrinking
    (1200.0, 0.0, 5.15, 80.0, 0.0, 0.0),                    # flat, no balance sheet
]


def test_growth_cap_rule():
    assert apply_growth_cap(GROWTH_CAP_PCT + 40) == (GROWTH_CAP_PCT, True)
    assert apply_growth_cap(GROWTH_CAP_PCT) == (GROWTH_CAP_PCT, False)
    assert apply_growth_cap(12.3) == (12.3, False)
    assert apply_growth_cap(-68.8) == (-68.8, False)  # no floor, by design
    assert apply_growth_cap(None) == (None, False)
    assert MODEL_RULES["growth_cap_pct"] == GROWTH_CAP_PCT


def test_calculator_does_not_hardcode_a_different_cap():
    html = CALCULATOR.read_text(encoding="utf-8")
    fallback = re.search(r"let growthCapPct = ([\d.]+);", html)
    assert fallback, "calculator no longer declares growthCapPct"
    assert float(fallback.group(1)) == GROWTH_CAP_PCT
    assert "growthCapMode = 'capped'" in html, "calculator must cap by default"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_python_and_javascript_dcf_agree():
    script = (
        "const { computeIV } = require(" + json.dumps(str(PAGE_MODELS)) + ");\n"
        + "const cases = " + json.dumps(CASES) + ";\n"
        + "console.log(JSON.stringify(cases.map(([cf, g, r, sh, debt, cash]) =>"
        + " computeIV(cf, g / 100, g / 200, 0.04, r / 100, debt, cash, sh, 1).ivPS)));\n"
    )
    out = subprocess.run(
        ["node", "-e", script], capture_output=True, text=True, check=True
    ).stdout
    js_values = json.loads(out)

    for case, js_iv in zip(CASES, js_values):
        cf, g, r, sh, debt, cash = case
        py_iv, err = calculate_intrinsic_value(cf, g, r, sh, debt, cash)
        assert err is None
        assert py_iv == pytest.approx(js_iv, abs=0.01), case


# ── Sector basis and plausibility rating ────────────────────────────────────

def test_sector_basis():
    from shared.dcf_rules import sector_basis
    assert sector_basis("Financial Services") == "earnings"
    assert sector_basis("Real Estate", "REIT - Residential") == "not_rated"
    # Real Estate also holds ordinary companies (brokers, data providers)
    assert sector_basis("Real Estate", "Real Estate Services") == "cash_flow"
    assert sector_basis("Real Estate") == "cash_flow"
    assert sector_basis("Technology") == "cash_flow"
    assert sector_basis(None) == "cash_flow"


def test_rate_result_thresholds():
    from shared.dcf_rules import (PLAUSIBLE_MAX_PRICE_MULTIPLE,
                                  PLAUSIBLE_MIN_PRICE_MULTIPLE, rate_result)
    price = 100.0
    assert rate_result("cash_flow", 150.0, price) == ("rated", None)
    assert rate_result("cash_flow", price * PLAUSIBLE_MAX_PRICE_MULTIPLE + 1, price) == (
        "low_confidence", "above_price_multiple")
    assert rate_result("cash_flow", price * PLAUSIBLE_MIN_PRICE_MULTIPLE - 1, price) == (
        "low_confidence", "below_price_multiple")
    assert rate_result("cash_flow", -5.0, price) == ("low_confidence", "negative_value")
    assert rate_result("cash_flow", None, price) == ("not_rated", "no_data")
    assert rate_result("not_rated", 150.0, price, "REIT - Office") == ("not_rated", "reit")
    # A base that cannot be discounted outranks whatever figure came with it, but not the industry
    assert rate_result("cash_flow", 150.0, price, base_reason="negative_cash_flow") == (
        "not_rated", "negative_cash_flow")
    assert rate_result("not_rated", None, price, "REIT - Office", "negative_cash_flow") == ("not_rated", "reit")


def test_financials_are_valued_on_earnings_without_net_debt():
    from scripts.fetch_sp500 import value_stock
    common = dict(method="ocf", ocf_m=3000.0, fcf_m=2000.0, ni_m=5000.0,
                  growth_applied_pct=8.0, discount_rate_pct=7.0, shares_millions=1000.0,
                  current_price=100.0)
    bank = value_stock(sector="Financial Services", debt_m=400000.0, cash_m=300000.0, **common)
    assert bank["method"] == "ni" and bank["basis"] == "earnings"
    expected, _ = calculate_intrinsic_value(5000.0, 8.0, 7.0, 1000.0, 0, 0)
    assert bank["intrinsic_value"] == expected  # debt and cash ignored
    assert bank["rating"] == "rated"

    # A bank's cash flow is not looked at, so a negative one does not stop the valuation
    drained = value_stock(sector="Financial Services", debt_m=0.0, cash_m=0.0,
                          **dict(common, ocf_m=-50000.0, fcf_m=-60000.0))
    assert drained["intrinsic_value"] == expected and drained["rating"] == "rated"

    # The same figures for an ordinary company go through cash flow and net debt
    other = value_stock(sector="Industrials", debt_m=400000.0, cash_m=300000.0, **common)
    assert other["method"] == "ocf" and other["intrinsic_value"] < 0
    assert (other["rating"], other["rating_reason"]) == ("low_confidence", "negative_value")


def test_reits_and_loss_makers_are_not_rated():
    from scripts.fetch_sp500 import value_stock
    args = dict(method="ocf", ocf_m=900.0, fcf_m=400.0, ni_m=300.0, growth_applied_pct=5.0,
                discount_rate_pct=7.0, shares_millions=100.0, debt_m=0.0, cash_m=0.0,
                current_price=50.0)
    reit = value_stock(sector="Real Estate", industry="REIT - Retail", **args)
    assert reit["intrinsic_value"] is None and reit["valuation_label"] == "N/A"
    assert (reit["rating"], reit["rating_reason"]) == ("not_rated", "reit")

    broker = value_stock(sector="Real Estate", industry="Real Estate Services", **args)
    assert broker["basis"] == "cash_flow" and broker["intrinsic_value"] is not None

    # A loss-maker is valued on free cash flow when that is positive, and not at all otherwise
    loss = dict(args, method="fcf", ni_m=-300.0)
    on_fcf = value_stock(sector="Technology", negative_earnings=True, **loss)
    assert on_fcf["method"] == "fcf" and on_fcf["rating"] == "rated"
    for fcf in (-400.0, None):
        burning = value_stock(sector="Technology", negative_earnings=True, **dict(loss, fcf_m=fcf))
        assert burning["intrinsic_value"] is None
        assert (burning["rating"], burning["rating_reason"]) == ("not_rated", "negative_earnings")

    bank = value_stock(sector="Financial Services", negative_earnings=True, **dict(args, ni_m=-300.0))
    assert (bank["rating"], bank["rating_reason"]) == ("not_rated", "negative_earnings")


def test_a_profitable_company_on_a_negative_base_is_not_rated():
    """The screener does not discount outflows, and does not move to another base to get a number."""
    from scripts.fetch_sp500 import value_stock
    from shared.dcf_rules import base_not_rated_reason

    assert base_not_rated_reason("cash_flow", -1.0) == "negative_cash_flow"
    assert base_not_rated_reason("cash_flow", -1.0, negative_earnings=True) == "negative_earnings"
    assert base_not_rated_reason("cash_flow", None, negative_earnings=True) == "negative_earnings"
    assert base_not_rated_reason("cash_flow", 250.0, negative_earnings=True) is None
    assert base_not_rated_reason("cash_flow", 250.0) is None
    assert base_not_rated_reason("cash_flow", None) is None          # missing is 'no_data', decided later
    assert base_not_rated_reason("earnings", -1.0) == "negative_earnings"
    assert base_not_rated_reason("earnings", 250.0) is None
    assert base_not_rated_reason("not_rated", -1.0) is None          # the industry is the reason

    args = dict(growth_applied_pct=7.0, discount_rate_pct=5.15, shares_millions=780.0,
                debt_m=92000.0, cash_m=450.0, current_price=129.0)
    # A utility: operating cash flow over 1.5 times net income selects free cash flow, which is negative
    utility = value_stock(sector="Utilities", method="fcf", ocf_m=11500.0, fcf_m=-5100.0, ni_m=5500.0, **args)
    # Earnings that do not turn into cash: operating cash flow, the default base, is negative
    builder = value_stock(sector="Technology", method="ocf", ocf_m=-6300.0, fcf_m=-6500.0, ni_m=3600.0, **args)
    # Net cash would have made the old figure positive; it is still not a value
    cash_rich = value_stock(sector="Technology", method="ocf", ocf_m=-80.0, fcf_m=-500.0, ni_m=9000.0,
                            **dict(args, debt_m=1000.0, cash_m=30000.0))
    for stock, method in ((utility, "fcf"), (builder, "ocf"), (cash_rich, "ocf")):
        assert stock["method"] == method and stock["basis"] == "cash_flow"   # the selection stands
        assert stock["intrinsic_value"] is None and stock["discount_pct"] is None
        assert stock["valuation_label"] == "N/A"
        assert (stock["rating"], stock["rating_reason"]) == ("not_rated", "negative_cash_flow")

    # Debt outweighing a positive cash flow is a different case and keeps its own reason
    indebted = value_stock(sector="Utilities", method="ocf", ocf_m=3000.0, fcf_m=500.0, ni_m=2500.0, **args)
    assert indebted["intrinsic_value"] < 0
    assert (indebted["rating"], indebted["rating_reason"]) == ("low_confidence", "negative_value")


def test_calculator_reports_the_same_rule():
    """The live API answers from the shared rule; the page names it and warns on it."""
    api = (ROOT / "api_server.py").read_text(encoding="utf-8")
    assert "base_not_rated_reason(basis, recommended_base_m, negative_earnings)" in api
    assert '"base_not_rated_reason": base_reason' in api
    html = CALCULATOR.read_text(encoding="utf-8")
    assert "d.base_not_rated_reason === 'negative_cash_flow'" in html
    assert 'id="negativeBaseBanner"' in html and "Not a valuation:" in html


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_calculator_offline_fallback_agrees_with_the_rule():
    """Offline, the page works the verdict out itself from the nightly cache: it must match Python's."""
    from shared.dcf_rules import base_not_rated_reason
    html = CALCULATOR.read_text(encoding="utf-8").replace("\r\n", "\n")
    match = re.search(r"function cacheEntryToApiData\(.*?\n}\n", html, re.S)
    assert match, "cacheEntryToApiData not found in the calculator page"
    cache = json.loads((ROOT / "docs/projects/screener/calculator_cache.json").read_text(encoding="utf-8"))
    entries = dict(cache["stocks"])
    base = {"company_name": "Test Co", "sector": "Technology", "industry": "Software", "current_price": 100.0,
            "debt_m": 0.0, "cash_m": 0.0, "shares_outstanding_m": 100.0, "beta": 1.0, "growth_1_5_pct": 5.0,
            "growth_source": "default", "discount_rate_pct": 6.0, "basis": "cash_flow"}
    entries.update({
        "_FCF": dict(base, method="fcf", ocf_m=900.0, fcf_m=-100.0, ni_ttm_m=300.0),
        "_OCF": dict(base, method="ocf", ocf_m=-50.0, fcf_m=-100.0, ni_ttm_m=300.0),
        "_LOSS": dict(base, method="fcf", ocf_m=900.0, fcf_m=-100.0, ni_ttm_m=-300.0),
        "_LOSS_NO_FCF": dict(base, method="fcf", ocf_m=900.0, fcf_m=None, ni_ttm_m=-300.0),
        "_LOSS_ON_FCF": dict(base, method="fcf", ocf_m=900.0, fcf_m=100.0, ni_ttm_m=-300.0),
        "_BANK_LOSS": dict(base, method="ni", basis="earnings", ocf_m=900.0, fcf_m=800.0, ni_ttm_m=-300.0),
        "_BANK": dict(base, method="ni", basis="earnings", ocf_m=-900.0, fcf_m=-800.0, ni_ttm_m=300.0),
        "_REIT": dict(base, method="ocf", basis="not_rated", ocf_m=-900.0, fcf_m=-800.0, ni_ttm_m=300.0),
    })
    script = (
        "const calcCache = { updated_at: null };\n" + match.group(0)
        + "const entries = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
        + "const out = {};\n"
        + "for (const t of Object.keys(entries)) out[t] = cacheEntryToApiData(t, entries[t]).base_not_rated_reason;\n"
        + "console.log(JSON.stringify(out));\n"
    )
    done = subprocess.run(["node", "-e", script], input=json.dumps(entries), capture_output=True,
                          text=True, encoding="utf-8", check=True)
    reasons = json.loads(done.stdout)

    seen = set()
    for ticker, e in entries.items():
        basis = e.get("basis") or "cash_flow"
        figure = e["ni_ttm_m"] if basis == "earnings" else (e["fcf_m"] if e["method"] == "fcf" else e["ocf_m"])
        negative = e["ni_ttm_m"] is not None and e["ni_ttm_m"] < 0
        expected = base_not_rated_reason(basis, figure, negative)
        assert reasons[ticker] == expected, ticker
        seen.add(expected)
    assert seen == {None, "negative_cash_flow", "negative_earnings"}


def test_snapshot_matches_the_rules():
    """The committed snapshot must be what the rules produce, not a stale copy."""
    from scripts.fetch_sp500 import value_stock
    snap = json.loads((ROOT / "docs/projects/screener/data.json").read_text(encoding="utf-8"))
    assert snap["model"] == json.loads(json.dumps(MODEL_RULES))
    for s in snap["stocks"]:
        if s.get("basis") is None:
            continue
        base = s["method"] if s["method"] in ("ocf", "fcf") else "ocf"
        neg = s["ni_ttm_m"] is not None and s["ni_ttm_m"] < 0
        v = value_stock(
            sector=s["sector"], industry=s["industry"], method=base, ocf_m=s["ocf_m"], fcf_m=s["fcf_m"],
            ni_m=s["ni_ttm_m"], growth_applied_pct=s["growth_applied_pct"],
            discount_rate_pct=s["discount_rate_pct"],
            shares_millions=s["shares_outstanding_m"], debt_m=s["debt_m"], cash_m=s["cash_m"],
            current_price=s["current_price"],
            negative_earnings=neg,
        )
        # A record written before a negative base stopped being valued (December 2026) carries
        # the old rule's figure until the nightly job rewrites the snapshot. This change does
        # not commit a regenerated snapshot, so such a record is checked against the old rule.
        if v["rating_reason"] == "negative_cash_flow" and s["rating_reason"] != "negative_cash_flow":
            old, _ = calculate_intrinsic_value(
                s["fcf_m"] if base == "fcf" else s["ocf_m"], s["growth_applied_pct"],
                s["discount_rate_pct"], s["shares_outstanding_m"], s["debt_m"], s["cash_m"])
            assert s["intrinsic_value"] == old and s["rating"] == "low_confidence", s["ticker"]
            continue
        for key in ("intrinsic_value", "rating", "rating_reason", "basis"):
            assert v[key] == s[key], (s["ticker"], key)
