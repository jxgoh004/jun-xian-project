"""The three bases of the DCF follow one rule when Yahoo lacks a quarter.

Operating cash flow, free cash flow and net income are each "the trailing
twelve months". On 20 December 2026 Yahoo had no June 2026 quarter for 39 of
the 503 S&P 500 companies' cash flow statements (42 income statements), and
the three figures then disagreed about what to do: operating cash flow and net
income summed the four quarters on record, counting a quarter of last year in
place of the missing one, while free cash flow fell back to the fiscal year.
The 1.5x test that chooses the base was comparing figures for different periods.

Checked against the companies' own filings for 30 of the 39: the four-quarter
sum was exact for none, the fiscal year for 2, and Yahoo's own trailing figure
(built from year-to-date filings) for 29. So the rule, for all three:

    four consecutive quarters -> their sum
    else Yahoo's trailing figure, when dated at the latest quarter on record
    else the latest fiscal year

Each figure carries the period it covers to the API, the nightly snapshot and
both pages, so no figure is labelled TTM on assumption. Nothing here touches
the network; the page tests run under Node.
"""
import json
import subprocess

import numpy as np
import pandas as pd
import pytest

from shared.fetchers import YahooFinanceFetcher
from tests.test_model_comparison import MODULE, STOCK_PAGE, needs_node
from tests.test_multiple_history import _FakeFetcher, _nightly_record

QUARTER_ENDS = ["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30"]
JUNE_MISSING = ["2026-09-30", "2026-03-31", "2025-12-31", "2025-09-30", "2025-06-30"]
HALF_YEARS = ["2026-06-30", "2025-12-31", "2025-06-30", "2024-12-31", "2024-06-30"]
FISCAL_YEAR_END = "2025-12-31"

NI = "Net Income Continuous Operations"
# Latest period first. Four latest quarters: 200, 160, 100. Yahoo's trailing: 230, 180, 135.
QUARTERLY_CASH = {"Operating Cash Flow": [50.0, 50.0, 50.0, 50.0, 1.0],
                  "Free Cash Flow": [40.0, 40.0, 40.0, 40.0, 1.0],
                  "Capital Expenditure": [-10.0, -10.0, -10.0, -10.0, -1.0]}
QUARTERLY_INCOME = {NI: [10.0, 20.0, 30.0, 40.0, 500.0]}
TRAILING_CASH = {"Operating Cash Flow": [230.0], "Free Cash Flow": [180.0], "Capital Expenditure": [-50.0]}
TRAILING_INCOME = {NI: [135.0]}
ANNUAL_CASH = {"Operating Cash Flow": [900.0], "Free Cash Flow": [700.0], "Capital Expenditure": [-200.0]}
ANNUAL_INCOME = {NI: [999.0]}

SUM = {"ocf": 200.0, "fcf": 160.0, "ni": 100.0}
YAHOO_TRAILING = {"ocf": 230.0, "fcf": 180.0, "ni": 135.0}
FISCAL_YEAR = {"ocf": 900.0, "fcf": 700.0, "ni": 999.0}


def _frame(rows, ends):
    return pd.DataFrame(rows, index=pd.to_datetime(ends)).T


class _Ticker:
    """Yahoo's lazily fetched statements, counting each request."""

    def __init__(self, quarterly_income, trailing_cash, trailing_income):
        self._frames = {"quarterly_financials": quarterly_income, "ttm_cashflow": trailing_cash,
                        "ttm_income_stmt": trailing_income}
        self.requests = []

    def __getattr__(self, name):
        if name.startswith("_") or name not in self._frames:
            raise AttributeError(name)
        self.requests.append(name)
        frame = self._frames[name]
        if isinstance(frame, Exception):
            raise frame
        return frame


def _company(quarter_ends=QUARTER_ENDS, trailing_end="2026-09-30", quarterly_cash=QUARTERLY_CASH,
             annual_cash=ANNUAL_CASH, annual_income=ANNUAL_INCOME):
    """A fetcher with every statement a base is read from; `trailing_end=None` for no Yahoo trailing figure."""
    fetcher = YahooFinanceFetcher.__new__(YahooFinanceFetcher)
    fetcher.symbol = "TEST"
    fetcher.info = {}
    fetcher.quarterly_cashflow = _frame(quarterly_cash, quarter_ends)
    fetcher.cash_flow = _frame(annual_cash, [FISCAL_YEAR_END]) if annual_cash else pd.DataFrame()
    fetcher.financials = _frame(annual_income, [FISCAL_YEAR_END]) if annual_income else pd.DataFrame()
    fetcher.balance_sheet = fetcher.quarterly_balance_sheet = pd.DataFrame()
    fetcher.ticker = _Ticker(
        _frame(QUARTERLY_INCOME, quarter_ends),
        _frame(TRAILING_CASH, [trailing_end]) if trailing_end else pd.DataFrame(),
        _frame(TRAILING_INCOME, [trailing_end]) if trailing_end else pd.DataFrame())
    return fetcher


def _bases(fetcher):
    bases = fetcher.get_trailing_bases()
    return ({key: base["value"] for key, base in bases.items()},
            {key: (base["basis"], base["period_end"]) for key, base in bases.items()})


# ── The rule ────────────────────────────────────────────────────────────────

def test_four_consecutive_quarters_are_summed_without_asking_for_more():
    fetcher = _company()
    values, periods = _bases(fetcher)
    assert values == SUM
    assert set(periods.values()) == {("ttm", "2026-09-30")}
    # 464 of 503 companies had every quarter on record: none costs a trailing request
    assert set(fetcher.ticker.requests) == {"quarterly_financials"}


def test_a_missing_quarter_takes_yahoos_trailing_figure_for_all_three_bases():
    """EOG, December 2026: $14,060M of operating cash flow filed and in Yahoo's trailing
    figure; $12,502M from the four quarters on record; $10,044M in the last fiscal year."""
    fetcher = _company(quarter_ends=JUNE_MISSING)
    values, periods = _bases(fetcher)
    assert values == YAHOO_TRAILING                       # not 200 / 160 / 100
    assert set(periods.values()) == {("ttm", "2026-09-30")}
    # One request per statement, however many figures are read from it
    fetcher.get_trailing_bases()
    fetcher.get_normalized_free_cash_flow()
    assert sorted(fetcher.ticker.requests) == ["quarterly_financials", "ttm_cashflow", "ttm_income_stmt"]


def test_a_missing_quarter_with_no_trailing_figure_takes_the_fiscal_year_for_all_three():
    for fetcher in (_company(quarter_ends=JUNE_MISSING, trailing_end=None),
                    # Yahoo's figure is for another period than the quarters on record
                    _company(quarter_ends=JUNE_MISSING, trailing_end="2026-06-30")):
        values, periods = _bases(fetcher)
        assert values == FISCAL_YEAR
        assert set(periods.values()) == {("annual", FISCAL_YEAR_END)}


def test_a_trailing_figure_newer_than_the_quarters_on_record_is_taken_and_dated_as_yahoo_dates_it():
    # Yahoo's quarterly statement can stop two quarters short of its own trailing figure
    stops_in_march = ["2026-03-31", "2025-12-31", "2025-03-31", "2024-12-31", "2024-09-30"]
    values, periods = _bases(_company(quarter_ends=stops_in_march))
    assert values == YAHOO_TRAILING
    assert set(periods.values()) == {("ttm", "2026-09-30")}


def test_four_filed_quarters_are_kept_and_dated_when_one_statement_stops_early():
    """General Motors, December 2026: Yahoo's cash flow statement stopped at June while its
    income statement ran to September. The four quarters on record are a true twelve months
    ($23,202M, as filed to June), so they stand, and each figure says which period it covers."""
    stops_in_june = ["2026-06-30", "2026-03-31", "2025-12-31", "2025-09-30", "2025-06-30"]
    fetcher = _company()
    fetcher.quarterly_cashflow = _frame(QUARTERLY_CASH, stops_in_june)
    values, periods = _bases(fetcher)
    assert values == SUM
    assert periods == {"ocf": ("ttm", "2026-06-30"), "fcf": ("ttm", "2026-06-30"), "ni": ("ttm", "2026-09-30")}
    assert set(fetcher.ticker.requests) == {"quarterly_financials"}


def test_a_failed_trailing_request_is_a_missing_figure_not_an_error():
    fetcher = _company(quarter_ends=JUNE_MISSING)
    fetcher.ticker._frames["ttm_cashflow"] = RuntimeError("429")
    values, periods = _bases(fetcher)
    assert (values["ocf"], periods["ocf"]) == (900.0, ("annual", FISCAL_YEAR_END))
    assert (values["ni"], periods["ni"]) == (135.0, ("ttm", "2026-09-30"))


def test_half_yearly_filers_take_the_fiscal_year_for_all_three():
    # Even with a trailing figure from Yahoo: two half-years are the fiscal year already
    fetcher = _company(quarter_ends=HALF_YEARS, trailing_end="2026-06-30")
    values, periods = _bases(fetcher)
    assert values == FISCAL_YEAR
    assert set(periods.values()) == {("annual", FISCAL_YEAR_END)}


def test_quarters_are_scaled_to_a_year_only_when_nothing_else_exists():
    recent = {name: values[:2] + [np.nan] * 3 for name, values in QUARTERLY_CASH.items()}
    listed = _company(quarterly_cash=recent, trailing_end=None)
    assert listed.get_operating_cash_flow() == 900.0     # the fiscal year, when there is one

    unlisted_last_year = _company(quarterly_cash=recent, trailing_end=None, annual_cash=None)
    bases = unlisted_last_year.get_trailing_bases()
    assert bases["ocf"] == {"value": 200.0, "basis": "annualised", "period_end": "2026-09-30"}


def test_a_base_with_no_figure_has_no_period():
    fetcher = _company(quarterly_cash={"Capital Expenditure": [-1.0] * 5}, annual_cash=None, annual_income=None)
    fetcher.ticker._frames["quarterly_financials"] = pd.DataFrame()
    assert fetcher.get_trailing_bases() == {
        key: {"value": None, "basis": None, "period_end": None} for key in ("ocf", "fcf", "ni")}
    assert fetcher.get_operating_cash_flow() == "N/A"
    assert fetcher.get_free_cash_flow_with_basis() == ("N/A", "annual")


def test_the_older_getters_return_the_same_figures():
    fetcher = _company(quarter_ends=JUNE_MISSING)
    assert fetcher.get_operating_cash_flow() == fetcher.get_operating_cash_flow_ttm() == 230.0
    assert fetcher.get_free_cash_flow_with_basis() == (180.0, "ttm")
    assert fetcher.get_free_cash_flow() == fetcher.get_free_cash_flow_ttm() == 180.0
    assert fetcher.get_net_income_continuing_ops_with_basis() == (135.0, "ttm")

    fiscal = _company(quarter_ends=JUNE_MISSING, trailing_end=None)
    assert fiscal.get_free_cash_flow_with_basis() == (700.0, "annual")
    assert fiscal.get_free_cash_flow_ttm() is None


def test_free_cash_flow_without_its_own_row_is_cash_flow_less_capital_spending_for_one_period():
    no_row = {name: values for name, values in QUARTERLY_CASH.items() if name != "Free Cash Flow"}
    fetcher = _company(quarter_ends=JUNE_MISSING, quarterly_cash=no_row)
    fetcher.ticker._frames["ttm_cashflow"] = _frame(
        {"Operating Cash Flow": [230.0], "Capital Expenditure": [-50.0]}, ["2026-09-30"])
    assert fetcher.get_trailing_bases()["fcf"] == {"value": 180.0, "basis": "ttm", "period_end": "2026-09-30"}


# ── What is built on the bases ──────────────────────────────────────────────

def test_normalized_fcf_averages_trailing_capital_spending_by_the_same_rule():
    annual = {name: values + [values[0]] * 2 for name, values in ANNUAL_CASH.items()}
    fetcher = _company(quarter_ends=JUNE_MISSING)
    fetcher.cash_flow = _frame(annual, ["2025-12-31", "2024-12-31", "2023-12-31"])
    result = fetcher.get_normalized_free_cash_flow()
    assert result["capex_periods"][0] == {"period": "TTM", "capex": 50.0}   # not the 40 on record
    assert result["ocf"] == 230.0

    # No trailing figure: the fiscal years alone, with no TTM period made of other quarters
    fiscal = _company(quarter_ends=JUNE_MISSING, trailing_end=None)
    fiscal.cash_flow = _frame(annual, ["2025-12-31", "2024-12-31", "2023-12-31"])
    assert [p["period"] for p in fiscal.get_normalized_free_cash_flow()["capex_periods"]] == [
        "FY2025", "FY2024", "FY2023"]


def test_the_trend_charts_ttm_point_is_the_figure_the_valuation_uses():
    trends = _company(quarter_ends=JUNE_MISSING).get_financial_trends()
    assert trends["years"][-1] == "TTM"
    assert (trends["operating_cash_flow"][-1], trends["free_cash_flow"][-1], trends["net_income"][-1]) == (
        pytest.approx(230.0 / 1e6), pytest.approx(180.0 / 1e6), pytest.approx(135.0 / 1e6))

    # A fiscal-year figure is not drawn a second time as "TTM"
    fiscal = _company(quarter_ends=JUNE_MISSING, trailing_end=None).get_financial_trends()
    ttm = fiscal["years"].index("TTM") if "TTM" in fiscal["years"] else None
    assert ttm is None or (fiscal["operating_cash_flow"][ttm], fiscal["net_income"][ttm]) == (None, None)


# ── The API and the nightly snapshot ────────────────────────────────────────

BASE_FIELDS = ("ocf_basis", "ocf_period_end", "fcf_basis", "fcf_period_end", "ni_basis", "ni_period_end")


def _api(monkeypatch, **overrides):
    import api_server
    fake = type("Fake", (_FakeFetcher,), dict(overrides, calls=[]))
    monkeypatch.setattr(api_server, "YahooFinanceFetcher", fake)
    response = api_server.app.test_client().get("/api/fetch-stock/TEST")
    assert response.status_code == 200
    return response.get_json()


def test_api_says_which_period_each_base_covers(monkeypatch):
    data = _api(monkeypatch, operating_cash_flow=(5e9, "ttm"), free_cash_flow=(4.5e9, "annual"),
                net_income=("N/A", "annual"))
    assert (data["ocf_millions"], data["ocf_basis"], data["ocf_period_end"]) == (5000.0, "ttm", "2026-09-30")
    assert (data["fcf_millions"], data["fcf_basis"], data["fcf_period_end"]) == (4500.0, "annual", "2025-12-31")
    assert (data["ni_millions"], data["ni_basis"], data["ni_period_end"]) == (None, None, None)


def test_snapshot_record_says_which_period_each_base_covers(monkeypatch):
    from scripts.fetch_sp500 import empty_record
    record, _ = _nightly_record(monkeypatch, operating_cash_flow=(5e9, "annual"), net_income=(4e9, "ttm"))
    assert (record["ocf_m"], record["ocf_basis"], record["ocf_period_end"]) == (5000.0, "annual", "2025-12-31")
    assert (record["ni_ttm_m"], record["ni_basis"], record["ni_period_end"]) == (4000.0, "ttm", "2026-09-30")
    assert (record["fcf_basis"], record["fcf_period_end"]) == ("ttm", "2026-09-30")
    assert list(record) == list(empty_record("TEST"))
    assert all(empty_record("TEST")[field] is None for field in BASE_FIELDS)


def test_api_and_nightly_job_read_the_three_bases_from_one_getter(monkeypatch):
    figures = dict(operating_cash_flow=(5123.4e6, "ttm"), free_cash_flow=(4321.9e6, "annual"),
                   net_income=(3456.7e6, "ttm"))
    data = _api(monkeypatch, **figures)
    record, _ = _nightly_record(monkeypatch, **figures)
    assert (data["ocf_millions"], data["fcf_millions"], data["ni_millions"]) == (
        record["ocf_m"], record["fcf_m"], record["ni_ttm_m"]) == (5123.4, 4321.9, 3456.7)
    assert all(data[field] == record[field] for field in BASE_FIELDS)


def test_the_calculators_offline_cache_keeps_the_periods():
    import inspect
    from scripts import fetch_sp500
    source = inspect.getsource(fetch_sp500.main)
    assert all(f'"{field}"' in source for field in BASE_FIELDS)


# ── The pages ───────────────────────────────────────────────────────────────

@needs_node
def test_a_period_is_named_only_when_it_is_known():
    script = (
        f"const MC = require({json.dumps(str(MODULE))});\n"
        "const cases = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
        "console.log(JSON.stringify(cases.map(c => MC.withPeriod('Net Income', c[0], c[1]))));\n"
    )
    cases = [["ttm", "2026-09-30"], ["annual", "2025-12-31"], ["annualised", "2026-07-31"],
             ["ttm", None], ["annual", None], [None, None], [None, "2026-09-30"]]
    done = subprocess.run(["node", "-e", script], input=json.dumps(cases),
                          capture_output=True, text=True, encoding="utf-8", check=True)
    assert json.loads(done.stdout) == [
        "Net Income (TTM to Sep 2026)", "Net Income (fiscal year to Dec 2025)",
        "Net Income (annualised, to Jul 2026)", "Net Income (TTM)", "Net Income (last fiscal year)",
        # A snapshot written before the fields existed: seven fiscal-year figures were labelled TTM
        "Net Income", "Net Income"]


def test_stock_page_labels_each_base_with_its_period():
    html = STOCK_PAGE.read_text(encoding="utf-8")
    assert "'Net Income (TTM)'" not in html
    for name, key in (("Net Income", "ni"), ("Operating Cash Flow", "ocf"), ("Free Cash Flow", "fcf")):
        assert f"ModelComparison.withPeriod('{name}', stock.{key}_basis, stock.{key}_period_end)" in html
