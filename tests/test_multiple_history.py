"""Market-history multiples: the calculator's second family of models.

What the market has typically paid for a company's earnings, sales and book
value, applied to today's figures. Covers the calculation in the Yahoo fetcher,
the API field that carries it, and the chart helpers the calculator page loads
from docs/shared/model-comparison.js (no network). The chart itself is covered
in tests/test_model_comparison.py.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pandas as pd
import pytest

from shared.fetchers.yahoo_finance import YahooFinanceFetcher

ROOT = Path(__file__).resolve().parents[1]
CALCULATOR = ROOT / "docs" / "projects" / "calculator" / "index.html"
CHART = ROOT / "docs" / "shared" / "model-comparison.js"

# yfinance statements are newest column first
YEARS = pd.to_datetime(["2025-12-31", "2024-12-31", "2023-12-31", "2022-12-31"])
QUARTERS = pd.to_datetime(["2026-09-30", "2026-06-30", "2026-03-31", "2025-12-31"])
PRICES = {2022: 50.0, 2023: 60.0, 2024: 80.0, 2025: 100.0}


def _closes(price_by_year, months=range(1, 13), tz=None):
    """One close per month at a flat price for each calendar year."""
    index = [pd.Timestamp(year=year, month=month, day=1) for year in price_by_year for month in months]
    values = [price_by_year[stamp.year] for stamp in index]
    return pd.Series(values, index=pd.DatetimeIndex(index, tz=tz))


def _frames(income, revenue, equity, avg_shares=100.0, end_shares=100.0,
            q_income=150.0, q_revenue=550.0, q_equity=1100.0, quarters=QUARTERS):
    """Annual and quarterly statements; a scalar is repeated for every year."""
    def per_year(value):
        return list(value) if isinstance(value, (list, tuple)) else [value] * 4

    financials = pd.DataFrame(
        [per_year(revenue), per_year(income), per_year(avg_shares)],
        index=["Total Revenue", "Net Income Common Stockholders", "Diluted Average Shares"], columns=YEARS)
    balance_sheet = pd.DataFrame(
        [per_year(equity), per_year(end_shares)],
        index=["Stockholders Equity", "Ordinary Shares Number"], columns=YEARS)
    quarterly_financials = pd.DataFrame(
        [[q_revenue] * 4, [q_income] * 4],
        index=["Total Revenue", "Net Income Common Stockholders"], columns=quarters)
    quarterly_balance_sheet = pd.DataFrame([[q_equity] * 4], index=["Stockholders Equity"], columns=quarters)
    return financials, balance_sheet, quarterly_financials, quarterly_balance_sheet


def _history(frames, closes=None, shares_now=100.0):
    closes = _closes(PRICES) if closes is None else closes
    return YahooFinanceFetcher._multiple_history(*frames, closes, shares_now)


# Earnings fall while the price rises, so P/E runs 10, 20, 30, 100 (oldest first).
BASE = dict(income=[100.0, 800.0 / 3, 300.0, 500.0],
            revenue=[2000.0, 1600.0, 1200.0, 1000.0],
            equity=[1000.0, 800.0, 600.0, 500.0])


def test_median_multiple_times_todays_figure():
    r = _history(_frames(**BASE))
    assert r["periods"] == ["FY2022", "FY2023", "FY2024", "FY2025"]
    assert r["avg_price"] == [50.0, 60.0, 80.0, 100.0]

    pe = r["pe"]
    assert pe["by_period"] == [10.0, 20.0, 30.0, 100.0]
    assert pe["typical"] == 25.0            # median: the 100x year does not drag it to the mean of 40
    assert pe["years_used"] == 4
    assert (pe["per_share_now"], pe["now_basis"]) == (6.0, "ttm")   # 4 quarters of 150 over 100 shares
    assert pe["value"] == 150.0 and pe["reason"] is None

    assert r["ps"]["by_period"] == [5.0, 5.0, 5.0, 5.0]
    assert (r["ps"]["per_share_now"], r["ps"]["value"]) == (22.0, 110.0)

    assert r["pb"]["by_period"] == [10.0, 10.0, 10.0, 10.0]
    assert (r["pb"]["per_share_now"], r["pb"]["now_basis"], r["pb"]["value"]) == (11.0, "mrq", 110.0)


def test_loss_years_are_left_out_and_too_few_years_gives_no_value():
    frames = _frames(**dict(BASE, income=[100.0, -50.0, -20.0, 500.0]))
    r = _history(frames)
    assert r["pe"]["by_period"] == [10.0, None, None, 100.0]
    assert (r["pe"]["typical"], r["pe"]["value"], r["pe"]["reason"]) == (None, None, "too_few_years")
    assert r["ps"]["value"] == 110.0        # sales still has four years


def test_no_value_when_todays_figure_is_not_positive():
    r = _history(_frames(**BASE, q_income=-10.0, q_equity=-40.0))
    assert r["pe"]["typical"] == 25.0
    assert (r["pe"]["value"], r["pe"]["reason"]) == (None, "not_positive_now")
    assert (r["pb"]["value"], r["pb"]["reason"]) == (None, "not_positive_now")


def test_each_share_count_row_is_restated_in_quoted_units():
    # Berkshire-style: average shares in the quoted class, period-end shares in a
    # class 1,500 times larger. Each row needs its own factor.
    flat = {year: 100.0 for year in PRICES}
    frames = _frames(income=750_000.0, revenue=3_000_000.0, equity=1_500_000.0,
                     avg_shares=150_000.0, end_shares=100.0,
                     q_income=187_500.0, q_revenue=750_000.0, q_equity=1_500_000.0)
    r = _history(frames, closes=_closes(flat), shares_now=150_000.0)
    assert r["pe"]["typical"] == 20.0       # 100 / (750,000 / 150,000)
    assert r["pb"]["typical"] == 10.0       # 100 / (1,500,000 / (100 x 1,500))
    assert r["pb"]["value"] == 100.0


def test_depositary_receipt_units():
    # Statements count 500 ordinary shares; the quoted line is 100 receipts of 5 each.
    frames = _frames(income=500.0, revenue=2000.0, equity=1000.0, avg_shares=500.0, end_shares=500.0)
    r = _history(frames, closes=_closes({year: 100.0 for year in PRICES}))
    assert r["pe"]["typical"] == 20.0       # 100 / (500 / 100 receipts)


def test_ordinary_buybacks_are_not_mistaken_for_a_unit_change():
    frames = _frames(income=500.0, revenue=2000.0, equity=1000.0,
                     avg_shares=[110.0, 115.0, 120.0, 125.0], end_shares=110.0)
    r = _history(frames, closes=_closes({year: 100.0 for year in PRICES}), shares_now=100.0)
    assert r["pe"]["by_period"] == [25.0, 24.0, 23.0, 22.0]    # each year on its own share count


def test_unrestated_split_is_refused():
    frames = _frames(**dict(BASE, avg_shares=[100.0, 100.0, 100.0, 10.0]))
    assert _history(frames) is None


def test_years_without_enough_prices_are_skipped():
    recent = {2024: 80.0, 2025: 100.0}
    r = _history(_frames(**BASE), closes=_closes(recent))
    assert r["periods"] == ["FY2024", "FY2025"]
    assert r["pe"]["reason"] == "too_few_years"

    eight_months = _closes(PRICES, months=range(5, 13))
    assert _history(_frames(**BASE), closes=eight_months) is None
    assert _history(_frames(**BASE), closes=pd.Series(dtype=float)) is None


def test_time_zone_aware_prices_are_accepted():
    r = _history(_frames(**BASE), closes=_closes(PRICES, tz="America/New_York"))
    assert r["pe"]["typical"] == 25.0


def test_half_year_filers_fall_back_to_the_latest_fiscal_year():
    halves = pd.to_datetime(["2026-06-30", "2025-12-31", "2025-06-30", "2024-12-31"])
    r = _history(_frames(**BASE, quarters=halves))
    assert (r["pe"]["per_share_now"], r["pe"]["now_basis"]) == (1.0, "annual")   # FY2025 income of 100
    assert (r["ps"]["per_share_now"], r["ps"]["now_basis"]) == (20.0, "annual")


def test_nothing_without_a_share_count():
    assert _history(_frames(**BASE), shares_now=None) is None
    assert _history(_frames(**BASE), shares_now=0) is None


# ── API field ───────────────────────────────────────────────────────────────

class _FakeFetcher:
    """Stands in for YahooFinanceFetcher inside the API (no network)."""
    financial_currency = "USD"
    history = {"periods": ["FY2025"], "avg_price": [100.0], "pe": {}, "ps": {}, "pb": {}}
    calls = []

    def __init__(self, symbol):
        self.symbol = symbol
        self.financials = None

    def fetch_all_data(self):
        return True

    def get_profile(self):
        return {"name": "Test Co", "sector": "Technology", "industry": "Software", "exchange": "NMS",
                "trading_currency": "USD", "financial_currency": self.financial_currency}

    @staticmethod
    def get_exchange_rate(from_currency, to_currency):
        return 1.0 if from_currency == to_currency else 0.03

    def get_last_price(self):
        return 100.0

    def get_total_shares_outstanding(self):
        return 100_000_000

    def get_operating_cash_flow(self):
        return 5e9

    net_income = (4e9, "ttm")

    def get_net_income_continuing_ops_with_basis(self):
        return self.net_income

    def get_net_income_continuing_ops_ttm(self):
        return self.net_income[0]

    free_cash_flow = (4.5e9, "ttm")

    def get_free_cash_flow_with_basis(self):
        return self.free_cash_flow

    operating_cash_flow = (5e9, "ttm")
    period_ends = {"ttm": "2026-09-30", "annual": "2025-12-31", "annualised": "2026-09-30"}

    def get_trailing_bases(self):
        """The real getter's shape, from the figures a test sets on the class."""
        def base(figure):
            value, basis = figure
            if not isinstance(value, (int, float)):
                return {"value": None, "basis": None, "period_end": None}
            return {"value": value, "basis": basis, "period_end": self.period_ends[basis]}
        return {"ocf": base(self.operating_cash_flow), "fcf": base(self.free_cash_flow),
                "ni": base(self.net_income)}

    def get_normalized_free_cash_flow(self):
        return None

    def get_total_debt(self):
        return 1e9

    def get_cash_and_short_term_investments(self):
        return 2e9

    def estimate_growth_rates(self):
        return {}

    def get_analyst_growth_estimate(self):
        return None

    def get_beta(self):
        return {"beta": 1.0, "source": "yahoo"}

    def get_multiple_history(self, shares_now):
        type(self).calls.append(shares_now)
        if isinstance(self.history, Exception):
            raise self.history
        return self.history


def _api_multiples(monkeypatch, **overrides):
    import api_server
    fake = type("Fake", (_FakeFetcher,), dict(overrides, calls=[]))
    monkeypatch.setattr(api_server, "YahooFinanceFetcher", fake)
    response = api_server.app.test_client().get("/api/fetch-stock/TEST")
    assert response.status_code == 200
    return response.get_json()["multiples"], fake.calls


def test_api_returns_the_multiples(monkeypatch):
    multiples, calls = _api_multiples(monkeypatch)
    assert multiples == dict(_FakeFetcher.history, available=True)
    assert calls == [100_000_000]           # the same share count the DCF divides by


def test_api_skips_multiples_when_statements_are_in_another_currency(monkeypatch):
    multiples, calls = _api_multiples(monkeypatch, financial_currency="TWD")
    assert multiples == {"available": False, "reason": "currency"}
    assert calls == []


def test_api_survives_a_failed_or_empty_history(monkeypatch):
    for history in (None, RuntimeError("yahoo is down")):
        multiples, _ = _api_multiples(monkeypatch, history=history)
        assert multiples == {"available": False, "reason": "history"}


# ── Nightly snapshot field ──────────────────────────────────────────────────
# The screener's stock page draws the same chart from data.json, so the nightly
# job stores the same `multiples` field, plus the normalized FCF base.

class _FakeNightlyFetcher(_FakeFetcher):
    """Adds what scripts/fetch_sp500.py reads on top of what the API reads."""
    info = {"longName": "Test Co", "sector": "Technology", "industry": "Software",
            "currency": "USD", "financialCurrency": "USD", "beta": 1.0}
    normalized = {"normalized_fcf": 4.2e9, "ocf": 5e9, "avg_capex": 0.8e9, "capex_periods": []}

    def get_free_cash_flow(self):
        return 4.5e9

    def get_financial_trends(self):
        return None

    def get_normalized_free_cash_flow(self):
        if isinstance(self.normalized, Exception):
            raise self.normalized
        return self.normalized


class _NoFinViz:
    def __init__(self, symbol):
        pass

    def fetch_data(self):
        return False


def _nightly_record(monkeypatch, fetch_multiples=True, **overrides):
    from scripts import fetch_sp500
    fake = type("Fake", (_FakeNightlyFetcher,), dict(overrides, calls=[]))
    monkeypatch.setattr(fetch_sp500, "YahooFinanceFetcher", fake)
    monkeypatch.setattr(fetch_sp500, "FinVizFetcher", _NoFinViz)
    return fetch_sp500.process_ticker("TEST", 1, 1, fetch_multiples=fetch_multiples), fake.calls


def test_snapshot_record_carries_the_multiples_and_normalized_fcf(monkeypatch):
    from scripts.fetch_sp500 import empty_record
    record, calls = _nightly_record(monkeypatch)
    assert record["multiples"] == dict(_FakeFetcher.history, available=True)   # the API's shape exactly
    assert calls == [100_000_000]             # the same share count the DCF divides by
    assert record["normalized_fcf_m"] == pytest.approx(4200.0)
    assert record["intrinsic_value"] is not None
    # A ticker that could not be fetched still has every field, so readers need one shape
    assert list(record) == list(empty_record("TEST"))
    json.dumps(record, allow_nan=False)       # a NaN would break JSON.parse for the whole snapshot


def test_snapshot_skips_multiples_when_statements_are_in_another_currency(monkeypatch):
    info = dict(_FakeNightlyFetcher.info, financialCurrency="TWD")
    record, calls = _nightly_record(monkeypatch, info=info)
    assert record["multiples"] == {"available": False, "reason": "currency"}
    assert calls == []


def test_snapshot_keeps_the_valuation_when_the_extras_fail(monkeypatch):
    for history in (None, RuntimeError("yahoo is down")):
        record, _ = _nightly_record(monkeypatch, history=history, normalized=RuntimeError("no capex rows"))
        assert record["multiples"] == {"available": False, "reason": "history"}
        assert record["normalized_fcf_m"] is None
        assert record["intrinsic_value"] is not None and record["rating"] != "not_rated"


def test_snapshot_can_leave_the_multiples_out(monkeypatch):
    record, calls = _nightly_record(monkeypatch, fetch_multiples=False)
    assert record["multiples"] == {"available": False, "reason": "not_fetched"}
    assert calls == []                        # no price request was made
    assert record["normalized_fcf_m"] == pytest.approx(4200.0)   # needs no extra request


def _run_job(monkeypatch, script):
    """Run the job's loop over a scripted list of outcomes, one per ticker.

    An outcome is "ok", "none" (no price history), "currency", "empty" (nothing
    fetched) or "boom" (the ticker raises). Returns (records, whether each
    ticker was asked for its multiples).
    """
    from scripts import fetch_sp500
    asked = []

    def fake_process(ticker, index, total, fetch_multiples=True):
        outcome = script[index - 1]
        asked.append(fetch_multiples)
        if outcome == "boom":
            raise RuntimeError("bad ticker")
        record = fetch_sp500.empty_record(ticker)
        if outcome == "empty":
            return record
        if not fetch_multiples:
            record["multiples"] = dict(fetch_sp500.MULTIPLES_NOT_FETCHED)
        elif outcome == "ok":
            record["multiples"] = {"available": True, "periods": ["FY2025"]}
        else:
            record["multiples"] = {"available": False, "reason": "currency" if outcome == "currency" else "history"}
        return record

    monkeypatch.setattr(fetch_sp500, "process_ticker", fake_process)
    records = fetch_sp500.process_all([f"T{i}" for i in range(len(script))], pause_s=0)
    return records, asked


def test_job_stops_asking_once_price_history_is_refused(monkeypatch):
    from scripts.fetch_sp500 import MULTIPLES_GIVE_UP_AFTER as LIMIT, MULTIPLES_NOT_FETCHED
    script = ["ok"] + ["none"] * LIMIT + ["ok", "ok"]
    records, asked = _run_job(monkeypatch, script)

    assert asked == [True] * (1 + LIMIT) + [False, False]
    assert records[0]["multiples"]["available"] is True
    # The refused tickers are marked the same way as the ones never asked for
    assert [r["multiples"] for r in records[1:]] == [MULTIPLES_NOT_FETCHED] * (LIMIT + 2)
    assert len(records) == len(script)                        # the valuations still ran for every ticker


def test_job_keeps_asking_through_scattered_gaps(monkeypatch):
    from scripts.fetch_sp500 import MULTIPLES_GIVE_UP_AFTER as LIMIT
    # A company with no history now and then is normal: an answer in between resets the count.
    # A ticker in another currency, a failed fetch and a ticker that raises say nothing either way.
    script = (["none"] * (LIMIT - 1) + ["ok"]) * 2 + ["none", "currency", "empty", "boom"] + ["none"] * (LIMIT - 2) + ["ok"]
    records, asked = _run_job(monkeypatch, script)

    assert all(asked)
    assert [r["multiples"] for r in records if r["multiples"] and r["multiples"].get("reason") == "not_fetched"] == []
    assert sum(1 for r in records if r["multiples"] == {"available": False, "reason": "history"}) == 3 * (LIMIT - 1)
    assert records[script.index("boom")]["multiples"] is None   # an empty record, and the run went on
    assert len(records) == len(script)


# ── Chart helpers the calculator page loads ─────────────────────────────────

@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_chart_summary_and_axis():
    script = "const { rangeSummary, rangeAxisMax } = require(" + json.dumps(str(CHART)) + ");" + """
console.log(JSON.stringify({
  summary:     rangeSummary([224.08, null, 211.88, NaN, -5, 294.08], 220),
  nothing:     rangeSummary([null, -1], 100),
  noPrice:     rangeSummary([10, 20], null),
  allClose:    rangeAxisMax([200, 294], 150, 3),
  clipped:     rangeAxisMax([1675, 221], 150, 3),
  priceOnTop:  rangeAxisMax([100], 350, 3),
  axisNoPrice: rangeAxisMax([100, 250], null, 3),
  empty:       rangeAxisMax([], null, 3),
}));
"""
    out = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)

    # Missing, non-numeric and negative values are not models
    assert out["summary"] == {"count": 3, "low": 211.88, "high": 294.08, "above": 2}
    assert out["nothing"] is None
    assert out["noPrice"]["above"] is None
    # The axis ends just past the largest bar or the price...
    assert out["allClose"] == pytest.approx(294 * 1.04)
    assert out["priceOnTop"] == pytest.approx(350 * 1.1 * 1.04)
    assert out["axisNoPrice"] == pytest.approx(250 * 1.04)
    assert out["empty"] == 0
    # ...but never beyond three times the price: a 1,675 bar is cut off at 450
    assert out["clipped"] == pytest.approx(450 * 1.04)


def test_calculator_page_draws_the_comparison():
    html = CALCULATOR.read_text(encoding="utf-8")
    assert "buildValuationRange({" in html, "calculate() no longer draws the model comparison"
    assert "d.multiples" in html, "the page no longer reads the API's market-history multiples"
    assert "buildMethodComparison" not in html, "the old method cards should be gone, not duplicated"
    # The chart's rules live in one module, shared with the screener's stock page
    assert html.index('<script src="../../shared/model-comparison.js"></script>') < html.index("ModelComparison.build(")
    assert "function computeIV(" not in html, "the page should not keep its own copy of the DCF"
