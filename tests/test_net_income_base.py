"""The Net Income base is one figure on both pages.

The model comparison chart is drawn twice: by the calculator, from the live
API, and by the screener's stock page, from the nightly snapshot. Its Net
income row used to start from the latest fiscal year on the calculator and
from the trailing twelve months on the stock page (Microsoft, December 2026:
$133.75B against $142.63B, a 6% difference in the value per share).

Both now read one getter: net income from continuing operations over the
trailing twelve months, the period operating and free cash flow already cover.
It is the income statement's line, so a divested business is left out, and it
follows the rule every trailing figure follows when Yahoo lacks a quarter
(tests/test_trailing_figures.py). These tests follow the figure from Yahoo's
statements, through the API and the nightly job, to the row on each page.
Nothing here touches the network; the chart tests run under Node.
"""
import json
import re
import subprocess

import numpy as np
import pandas as pd
import pytest

from tests.test_model_comparison import (CALCULATOR, CENT, MODULE, ROW_ORDER, _calculator_case,
                                         _calculator_chart, _from_snapshot, _python_dcf, _record, _rows,
                                         needs_node)
from tests.test_multiple_history import _FakeFetcher, _FakeNightlyFetcher, _NoFinViz
from tests.test_profile_fallbacks import _fetcher

QUARTER_ENDS = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30"]


def _frame(rows, ends=QUARTER_ENDS):
    return pd.DataFrame(rows, index=pd.to_datetime(ends)).T


def _statements(quarterly_income=None, quarterly_cashflow=None, annual_income=None, trailing_income=None):
    """A fetcher holding only the statements the net income figure is read from."""
    fetcher = _fetcher({})
    fetcher.ticker.quarterly_financials = quarterly_income if quarterly_income is not None else pd.DataFrame()
    fetcher.ticker.ttm_income_stmt = trailing_income if trailing_income is not None else pd.DataFrame()
    fetcher.quarterly_cashflow = quarterly_cashflow if quarterly_cashflow is not None else pd.DataFrame()
    fetcher.financials = annual_income if annual_income is not None else pd.DataFrame()
    return fetcher


FISCAL_YEAR = _frame({"Net Income": [999.0]}, ["2025-12-31"])
INCOME_LINE = "Net Income Continuous Operations"       # income statement: continuing operations
CASH_FLOW_LINE = "Net Income From Continuing Operations"  # cash flow statement: total net income
# Yahoo had no June 2026 quarter for 42 S&P 500 income statements on 20 December 2026
JUNE_MISSING = ["2026-09-30", "2026-03-31", "2025-12-31", "2025-09-30", "2025-06-30"]


# ── The getter ──────────────────────────────────────────────────────────────

def test_net_income_is_the_four_latest_quarters_of_the_income_statement():
    fetcher = _statements(quarterly_income=_frame({INCOME_LINE: [10.0, 20.0, 30.0, 40.0, 500.0]}),
                          annual_income=FISCAL_YEAR)
    assert fetcher.get_net_income_continuing_ops_with_basis() == (100.0, "ttm")
    assert fetcher.get_net_income_continuing_ops_ttm() == 100.0


def test_net_income_leaves_out_a_business_that_was_sold():
    """The cash flow statement opens with total net income, under nearly the same name.

    Martin Marietta, four quarters to September 2026: $2,299M on the cash flow
    statement's line, which is the filed total with the gain on the business it
    sold; $824M from continuing operations on the income statement. A DCF
    projects the business that remains."""
    fetcher = _statements(
        quarterly_cashflow=_frame({CASH_FLOW_LINE: [414.0, 328.0, 1550.0, 7.0, 500.0]}),
        quarterly_income=_frame({INCOME_LINE: [414.0, 328.0, 75.0, 7.0, 500.0]}),
        annual_income=FISCAL_YEAR)
    assert fetcher.get_net_income_continuing_ops_with_basis() == (824.0, "ttm")


def test_net_income_is_before_minority_owners_share():
    fetcher = _statements(
        quarterly_income=_frame({"Net Income": [9.0, 19.0, 29.0, 39.0, 499.0],
                                 INCOME_LINE: [10.0, 20.0, 30.0, 40.0, 500.0]}),
        annual_income=FISCAL_YEAR)
    assert fetcher.get_net_income_continuing_ops_with_basis() == (100.0, "ttm")

    # The line is absent for a few companies; net income to shareholders stands in
    without = _statements(quarterly_income=_frame({"Net Income": [9.0, 19.0, 29.0, 39.0, 499.0]}),
                          annual_income=FISCAL_YEAR)
    assert without.get_net_income_continuing_ops_with_basis() == (96.0, "ttm")


def test_net_income_is_yahoos_trailing_figure_when_a_quarter_is_missing():
    """Summing the four quarters on record would count a quarter of last year twice over.

    Amazon, December 2026: $134,779M filed for the twelve months to September
    and in Yahoo's trailing figure; $93,319M from the four quarters on record;
    $77,670M in the last fiscal year."""
    quarters = _frame({INCOME_LINE: [10.0, 20.0, 30.0, 40.0, 500.0]}, JUNE_MISSING)
    trailing = _frame({INCOME_LINE: [135.0]}, ["2026-09-30"])
    fetcher = _statements(quarterly_income=quarters, trailing_income=trailing, annual_income=FISCAL_YEAR)
    assert fetcher.get_net_income_continuing_ops_with_basis() == (135.0, "ttm")


def test_net_income_is_the_fiscal_year_when_there_is_no_trailing_figure_either():
    quarters = _frame({INCOME_LINE: [10.0, 20.0, 30.0, 40.0, 500.0]}, JUNE_MISSING)
    fetcher = _statements(quarterly_income=quarters, annual_income=FISCAL_YEAR)
    # Not the 100 the four quarters on record sum to: they are not twelve months
    assert fetcher.get_net_income_continuing_ops_with_basis() == (999.0, "annual")

    # A trailing figure dated at another quarter is not the period on record
    stale = _statements(quarterly_income=quarters, annual_income=FISCAL_YEAR,
                        trailing_income=_frame({INCOME_LINE: [135.0]}, ["2026-06-30"]))
    assert stale.get_net_income_continuing_ops_with_basis() == (999.0, "annual")


def test_a_recent_listing_is_not_annualised_while_a_better_figure_exists():
    two_quarters = _frame({INCOME_LINE: [10.0, 20.0, np.nan, np.nan, np.nan]})
    trailing = _frame({INCOME_LINE: [70.0]}, ["2026-09-30"])
    assert _statements(quarterly_income=two_quarters, trailing_income=trailing,
                       annual_income=FISCAL_YEAR).get_net_income_continuing_ops_with_basis() == (70.0, "ttm")
    assert _statements(quarterly_income=two_quarters,
                       annual_income=FISCAL_YEAR).get_net_income_continuing_ops_with_basis() == (999.0, "annual")
    # Nothing but the two quarters: scaled to a year, and labelled as such
    assert _statements(quarterly_income=two_quarters).get_net_income_continuing_ops_with_basis() == (
        60.0, "annualised")


def test_net_income_falls_back_to_the_fiscal_year_for_half_yearly_filers():
    two_halves = _frame({INCOME_LINE: [10.0, np.nan, 30.0, np.nan, np.nan]})
    four_halves = _frame({INCOME_LINE: [10.0, 30.0, 20.0, 40.0]},
                         ["2026-06-30", "2025-12-31", "2025-06-30", "2024-12-31"])
    for half_years in (two_halves, four_halves):
        fetcher = _statements(quarterly_income=half_years, annual_income=FISCAL_YEAR)
        # Not annualised (80, twice the year's 40) and not summed across two years (100)
        assert fetcher.get_net_income_continuing_ops_with_basis() == (999.0, "annual")


def test_net_income_is_missing_rather_than_invented():
    assert _statements().get_net_income_continuing_ops_with_basis() == ("N/A", "annual")
    assert _statements().get_net_income_continuing_ops_ttm() == "N/A"


# ── The API ─────────────────────────────────────────────────────────────────

def _api(monkeypatch, **overrides):
    import api_server
    fake = type("Fake", (_FakeFetcher,), dict(overrides, calls=[]))
    monkeypatch.setattr(api_server, "YahooFinanceFetcher", fake)
    response = api_server.app.test_client().get("/api/fetch-stock/TEST")
    assert response.status_code == 200
    return response.get_json()


def _annual_net_income(amount):
    """The row the API used to read for the Net Income base."""
    return _frame({"Net Income": [amount]}, ["2025-12-31"])


def test_api_net_income_base_is_the_trailing_figure(monkeypatch):
    data = _api(monkeypatch, net_income=(4e9, "ttm"), financials=_annual_net_income(3e9))
    assert data["ni_millions"] == 4000.0                  # not the fiscal year's 3,000
    assert data["ni_cont_ops_millions"] == data["ni_millions"]
    assert data["ni_basis"] == "ttm"

    half_yearly = _api(monkeypatch, net_income=(3e9, "annual"))
    assert (half_yearly["ni_millions"], half_yearly["ni_basis"]) == (3000.0, "annual")

    missing = _api(monkeypatch, net_income=("N/A", "annual"))
    assert (missing["ni_millions"], missing["ni_basis"]) == (None, None)


def test_api_financial_company_is_valued_on_the_same_figure(monkeypatch):
    profile = dict(_FakeFetcher("X").get_profile(), sector="Financial Services", industry="Banks - Diversified")
    data = _api(monkeypatch, get_profile=lambda self: profile, financials=_annual_net_income(3e9))
    assert (data["basis"], data["recommended_method"]) == ("earnings", "ni")
    assert data["ni_millions"] == 4000.0


def test_api_tests_for_a_loss_over_the_trailing_twelve_months_as_the_screener_does(monkeypatch):
    # A loss in the last fiscal year, since recovered: the screener stays on operating cash flow
    recovered = _api(monkeypatch, net_income=(4e9, "ttm"), financials=_annual_net_income(-1e9))
    assert (recovered["negative_earnings"], recovered["recommended_method"]) == (False, "ocf")

    loss = _api(monkeypatch, net_income=(-1e9, "ttm"), financials=_annual_net_income(3e9))
    assert (loss["negative_earnings"], loss["recommended_method"], loss["switch_reason"]) == (
        True, "fcf", "negative_earnings")


def test_api_and_nightly_job_read_net_income_from_one_getter(monkeypatch):
    from scripts import fetch_sp500
    data = _api(monkeypatch, net_income=(3456.7e6, "ttm"))

    fake = type("Fake", (_FakeNightlyFetcher,), {"net_income": (3456.7e6, "ttm"), "calls": []})
    monkeypatch.setattr(fetch_sp500, "YahooFinanceFetcher", fake)
    monkeypatch.setattr(fetch_sp500, "FinVizFetcher", _NoFinViz)
    record = fetch_sp500.process_ticker("TEST", 1, 1)

    assert data["ni_millions"] == record["ni_ttm_m"] == 3456.7


# ── The row on each page ────────────────────────────────────────────────────

@needs_node
def test_net_income_row_is_the_same_on_both_pages():
    """One company, as the API returns it and as the snapshot stores it."""
    net_income = 3456.7
    record = _record(ni_ttm_m=net_income)
    stock_page = _rows(_from_snapshot({"company": record})["company"])

    api = {"ni_millions": net_income, "ni_cont_ops_millions": net_income, "ni_basis": "ttm"}
    case = _calculator_case(api, method="ocf", CF=5000.0, ivFinal=_python_dcf(5000.0))
    calculator = {row["key"]: row for row in _calculator_chart({"company": case})["company"]["rows"]}

    assert [key for key in ROW_ORDER if stock_page[key]["active"]] == ["ocf"]
    assert [key for key in ROW_ORDER if calculator[key]["active"]] == ["ocf"]
    assert calculator["ni"]["value"] == stock_page["ni"]["value"]          # to the last decimal, not the cent
    assert calculator["ni"]["value"] == pytest.approx(_python_dcf(net_income), abs=CENT)
    assert calculator["ni"]["how"] == stock_page["ni"]["how"] == "from $3.46B a year"


@needs_node
def test_a_financial_company_gets_the_same_value_on_both_pages():
    net_income = 3456.7
    bank = _record(sector="Financial Services", industry="Banks - Diversified", ni_ttm_m=net_income)
    stock_page = _rows(_from_snapshot({"bank": bank})["bank"])

    api = {"basis": "earnings", "ni_millions": net_income, "ni_cont_ops_millions": net_income}
    case = _calculator_case(api, method="ni", CF=net_income, debt=0, cash=0,
                            ivFinal=_python_dcf(net_income, debt=0, cash=0))
    calculator = {row["key"]: row for row in _calculator_chart({"bank": case})["bank"]["rows"]}

    assert calculator["ni"]["value"] == stock_page["ni"]["value"] == bank["intrinsic_value"]


# ── The calculator page ─────────────────────────────────────────────────────

def _page_function(name):
    html = CALCULATOR.read_text(encoding="utf-8").replace("\r\n", "\n")
    match = re.search(rf"function {name}\(.*?\n}}\n", html, re.S)
    assert match, f"{name} not found in the calculator page"
    return match.group(0)


def test_calculator_takes_the_base_from_the_api_for_every_company():
    html = CALCULATOR.read_text(encoding="utf-8")
    # The page used to swap the trailing figure in for financial companies only
    assert "d.ni_millions = " not in html
    for function in ("onMethodChange", "populateFromData", "showVerifyPanel", "buildValuationRange"):
        assert re.search(r"\bni: (lastData|d)\.ni_millions\b", _page_function(function)), function


@needs_node
def test_calculator_names_the_period_and_keeps_the_figure_offline():
    record = _record(ni_ttm_m=3456.7, company_name="Test Co", beta=1.0, growth_source="default",
                     ni_basis="annual", ni_period_end="2025-12-31")
    script = (
        f"const ModelComparison = require({json.dumps(str(MODULE))});\n"
        "const calcCache = { updated_at: null };\n"
        "const fmtM = n => String(n), fmtPrice = fmtM, fmtShares = fmtM;\n"
        "const cell = { classList: { add() {}, remove() {} }, style: {}, set innerHTML(v) { this.html = v; },\n"
        "  get innerHTML() { return this.html || ''; }, set textContent(v) {} };\n"
        "const cells = {};\n"
        "const document = { getElementById: id => cells[id] || (cells[id] = Object.create(cell)) };\n"
        + _page_function("cacheEntryToApiData") + _page_function("showVerifyPanel")
        + "const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
        "const text = () => cells.verifyGrid.innerHTML.replace(/<[^>]*>/g, ' ').replace(/\\s+/g, ' ');\n"
        "const offline = cacheEntryToApiData('TEST', input.record);\n"
        "const out = { offline: offline.ni_millions, labels: {} };\n"
        "const periods = { ttm: '2026-09-30', annual: '2025-12-31', annualised: '2026-09-30' };\n"
        "for (const basis of ['ttm', 'annual', 'annualised', null]) {\n"
        "  const d = Object.assign({}, input.api, { ni_basis: basis, ni_period_end: periods[basis] || null });\n"
        "  showVerifyPanel(d, 'ni');\n"
        "  out.labels[basis] = text();\n"
        "}\n"
        "showVerifyPanel(Object.assign({}, input.api, offline, { sources: {} }), 'ni');\n"
        "out.labels.offline = text();\n"
        "console.log(JSON.stringify(out));\n"
    )
    api = {"symbol": "TEST", "company_name": "Test Co", "sector": "Technology", "industry": "Software",
           "currency": "USD", "trading_currency": "USD", "exchange": "NMS", "current_price": 100.0,
           "ocf_millions": 5000.0, "fcf_millions": 4000.0, "normalized_fcf_millions": 4200.0,
           "ni_millions": 3456.7, "ni_cont_ops_millions": 3456.7, "debt_millions": 6000.0,
           "cash_millions": 2000.0, "shares_millions": 500.0, "beta": 1.0, "discount_rate_pct": 6.26,
           "growth_1_5_pct": 10.0, "growth_6_10_pct": 5.0, "growth_source": "Default (5%)",
           "ocf_basis": "ttm", "ocf_period_end": "2026-09-30",
           "sources": {"yahoo_finance": True}}
    done = subprocess.run(["node", "-e", script], input=json.dumps({"record": record, "api": api}),
                          capture_output=True, text=True, encoding="utf-8", check=True)
    out = json.loads(done.stdout)

    assert out["offline"] == 3456.7                       # the snapshot's ni_ttm_m, as before
    assert "Net Income (TTM to Sep 2026) YF 3456.7 used for DCF" in out["labels"]["ttm"]
    assert "Net Income (fiscal year to Dec 2025) YF 3456.7 used for DCF" in out["labels"]["annual"]
    assert "Net Income (annualised, to Sep 2026) YF 3456.7 used for DCF" in out["labels"]["annualised"]
    assert "OCF (TTM to Sep 2026) YF 5000" in out["labels"]["ttm"]
    # A period that is not known is not named: no figure is called TTM on assumption
    assert "Net Income YF 3456.7 used for DCF" in out["labels"]["null"]
    # The offline snapshot now carries each base's period
    assert "Net Income (fiscal year to Dec 2025) YF 3456.7 used for DCF" in out["labels"]["offline"]
