import yfinance as yf
import pandas as pd
import time
from datetime import datetime, timedelta

class YahooFinanceFetcher:
    """Fetches financial data from Yahoo Finance for intrinsic value calculations"""

    def __init__(self, symbol):
        """Initialize with stock symbol"""
        self.symbol = symbol.upper()
        self.ticker = yf.Ticker(self.symbol)  # yfinance manages its own curl_cffi/Chrome session
        self.info = None
        self.financials = None
        self.cash_flow = None
        self.quarterly_cashflow = None
        self.balance_sheet = None
        self.quarterly_balance_sheet = None

    def fetch_all_data(self):
        """Fetch all required data for intrinsic value calculation"""
        print(f"Fetching data for {self.symbol}...")

        for attempt in range(1, 4):
            try:
                # Basic company info. Yahoo rate-limits this endpoint on shared
                # cloud hosts; the statements below come from endpoints that
                # still answer, so carry on without it (see get_profile/get_beta).
                try:
                    self.info = self.ticker.info
                except Exception as e:
                    print(f"Company profile unavailable for {self.symbol}: {e}")
                    self.info = {}

                # Financial statements
                self.financials = self.ticker.financials
                self.cash_flow = self.ticker.cashflow
                self.quarterly_cashflow = self.ticker.quarterly_cashflow
                self.balance_sheet = self.ticker.balance_sheet
                self.quarterly_balance_sheet = self.ticker.quarterly_balance_sheet

                return True
            except Exception as e:
                print(f"Error fetching data (attempt {attempt}/3): {e}")
                if attempt < 3:
                    time.sleep(2 ** attempt)  # 2s, 4s
        return False
    
    def get_current_price(self):
        """Get current stock price"""
        if not self.info:
            self.fetch_all_data()
        
        return self.info.get('currentPrice', self.info.get('previousClose', 'N/A'))
    
    def get_shares_outstanding(self):
        """Get shares outstanding"""
        if not self.info:
            self.fetch_all_data()
            
        return self.info.get('sharesOutstanding', self.info.get('impliedSharesOutstanding', 'N/A'))
    
    def get_total_shares_outstanding(self):
        """Total share count across all share classes, in the units of the quoted line.

        Yahoo's `sharesOutstanding` covers only the quoted class (Alphabet: Class A
        only, about half the company), which inflates any per-share value.
        `impliedSharesOutstanding` is market cap / price, so it covers every class.
        Falls back to `fast_info`, which uses a different Yahoo endpoint and can
        still answer when `info` comes back empty.
        """
        info = self.info or {}
        for key in ('impliedSharesOutstanding', 'sharesOutstanding'):
            value = info.get(key)
            if isinstance(value, (int, float)) and value == value and value > 0:
                return value
        try:
            value = self.ticker.fast_info['shares']
            if isinstance(value, (int, float)) and value == value and value > 0:
                return value
        except Exception:
            pass
        return None

    def get_last_price(self):
        """Latest price, falling back to `fast_info` when `info` is empty."""
        info = self.info or {}
        for key in ('currentPrice', 'previousClose'):
            value = info.get(key)
            if isinstance(value, (int, float)) and value == value and value > 0:
                return value
        try:
            value = self.ticker.fast_info['last_price']
            if isinstance(value, (int, float)) and value == value and value > 0:
                return value
        except Exception:
            pass
        return None

    def get_analyst_growth_estimate(self):
        """Forward EPS growth from Yahoo's analyst consensus.

        Prefers the long-term (LTG) figure; Yahoo currently leaves that blank for
        most stocks, so this usually returns next fiscal year's expected EPS growth.
        Returns {"rate": decimal, "basis": "long_term" | "next_year"} or None.
        """
        try:
            table = self.ticker.growth_estimates
            if table is None or table.empty or 'stockTrend' not in table.columns:
                return None
            trend = table['stockTrend']
            for row, basis in (('LTG', 'long_term'), ('+1y', 'next_year')):
                if row in trend.index:
                    value = trend.loc[row]
                    if isinstance(value, (int, float)) and value == value and value > 0:
                        return {"rate": float(value), "basis": basis}
        except Exception:
            pass
        return None

    def get_profile(self):
        """Company name, sector, industry, exchange and currencies.

        Reads Yahoo's company profile (`info`) first. When Yahoo withholds it,
        falls back to the price-chart metadata (name, exchange, trading currency)
        and the search endpoint (sector, industry), which are separate endpoints.

        `financial_currency` is the currency the statements are reported in. When
        the profile is unavailable it is read from the statements endpoint itself
        (see `_statement_currency`), and is None only if that fails too — the
        trading currency is NOT a safe substitute (TSM trades in USD, reports TWD).
        """
        info = self.info or {}
        profile = {
            "name":               info.get("longName") or info.get("shortName"),
            "sector":             info.get("sector"),
            "industry":           info.get("industry"),
            "exchange":           info.get("exchange"),
            "trading_currency":   info.get("currency"),
            "financial_currency": info.get("financialCurrency"),
        }

        if not (profile["name"] and profile["exchange"] and profile["trading_currency"]):
            try:
                meta = self.ticker.history_metadata or {}
                profile["name"] = profile["name"] or meta.get("longName") or meta.get("shortName")
                profile["exchange"] = profile["exchange"] or meta.get("exchangeName")
                profile["trading_currency"] = profile["trading_currency"] or meta.get("currency")
            except Exception:
                pass

        if not (profile["sector"] and profile["industry"] and profile["name"]):
            try:
                quotes = yf.Search(self.symbol, max_results=5, news_count=0).quotes
                match = next((q for q in quotes if q.get("symbol") == self.symbol), None)
                if match:
                    profile["name"] = profile["name"] or match.get("longname") or match.get("shortname")
                    profile["sector"] = profile["sector"] or match.get("sector")
                    profile["industry"] = profile["industry"] or match.get("industry")
                    profile["exchange"] = profile["exchange"] or match.get("exchange")
            except Exception:
                pass

        if not profile["financial_currency"]:
            profile["financial_currency"] = self._statement_currency()

        return profile

    def _statement_currency(self):
        """Currency the financial statements are reported in, or None.

        Yahoo's statements endpoint tags every figure with a currency code, but
        yfinance drops it when building its DataFrames. Ask the same endpoint for
        one line item and read the tag.
        """
        try:
            now = int(time.time())
            response = self.ticker._data.get(
                url=f"https://query2.finance.yahoo.com/ws/fundamentals-timeseries/v1/finance/timeseries/{self.symbol}",
                params={"symbol": self.symbol, "type": "annualOperatingCashFlow,annualTotalRevenue",
                        "period1": now - 3 * 365 * 86400, "period2": now},
            )
            for series in response.json()["timeseries"]["result"]:
                for points in series.values():
                    if not isinstance(points, list):
                        continue
                    for point in points:
                        code = point.get("currencyCode") if isinstance(point, dict) else None
                        if isinstance(code, str) and len(code) == 3:
                            return code.upper()
        except Exception:
            pass
        return None

    @staticmethod
    def get_exchange_rate(from_currency, to_currency):
        """Units of `to_currency` per one unit of `from_currency`, or None.

        Used to convert a per-share value in the reporting currency into the
        currency the stock trades in.
        """
        if not from_currency or not to_currency:
            return None
        if from_currency == to_currency:
            return 1.0
        try:
            rate = yf.Ticker(f"{from_currency}{to_currency}=X").fast_info["last_price"]
            if isinstance(rate, (int, float)) and rate == rate and rate > 0:
                return float(rate)
        except Exception:
            pass
        return None

    def get_beta(self):
        """Beta, with its source: {"beta": float, "source": "yahoo" | "computed"} or None.

        Uses Yahoo's published beta when the profile has it. Otherwise computes
        it the way Yahoo does — five years of monthly returns against the S&P 500 —
        from the price-history endpoint.
        """
        published = (self.info or {}).get("beta")
        if isinstance(published, (int, float)) and published == published:
            return {"beta": float(published), "source": "yahoo"}
        try:
            stock = self.ticker.history(period="5y", interval="1mo", auto_adjust=True)["Close"]
            index = yf.Ticker("^GSPC").history(period="5y", interval="1mo", auto_adjust=True)["Close"]
            return self._beta_from_prices(stock, index)
        except Exception:
            return None

    @staticmethod
    def _beta_from_prices(stock_close, index_close, min_months=24):
        """Regression beta of monthly returns; None with under `min_months` of overlap."""
        def monthly(series):
            series = series.dropna()
            series.index = pd.to_datetime(series.index).tz_localize(None).to_period("M")
            return series[~series.index.duplicated(keep="last")].pct_change().dropna()

        returns = pd.concat([monthly(stock_close), monthly(index_close)], axis=1, join="inner").dropna()
        if len(returns) < min_months:
            return None
        variance = returns.iloc[:, 1].var()
        if not variance or variance != variance:
            return None
        beta = returns.iloc[:, 0].cov(returns.iloc[:, 1]) / variance
        if beta != beta:
            return None
        return {"beta": round(float(beta), 3), "source": "computed"}

    def get_current_eps(self):
        """Get current earnings per share (TTM)"""
        if not self.info:
            self.fetch_all_data()
            
        return self.info.get('trailingEps', self.info.get('forwardEps', 'N/A'))
    
    # ── Trailing twelve months ──────────────────────────────────────────────
    # Operating cash flow, free cash flow and net income are read by one rule
    # (`_trailing`), so the three bases of the DCF cover the same period and the
    # 1.5x test compares like with like.

    OCF_ROWS = ('Operating Cash Flow', 'Total Cash From Operating Activities',
                'Cash From Operating Activities')
    FCF_ROWS = ('Free Cash Flow',)
    CAPEX_ROWS = ('Capital Expenditure', 'Capital Expenditures', 'Capex')
    # The income statement's net income from continuing operations, before
    # minority owners' share. The cash flow statement's line of nearly the same
    # name is the statement's opening line: total net income, with a divested
    # business and the gain on selling it included.
    NI_ROWS = ('Net Income Continuous Operations',
               'Net Income Including Noncontrolling Interests', 'Net Income')

    # Four consecutive quarters span about 273 days from the first period end
    # to the last; with one missing they span a year or more.
    CONSECUTIVE_QUARTERS_MAX_DAYS = 300
    # Yahoo's own trailing figure counts only when it is dated at the latest
    # quarter on record, or later: never when it is for an older period.
    SAME_PERIOD_MAX_DAYS = 20

    @staticmethod
    def _row(frame, names):
        """First of `names` with figures in `frame`: a Series, newest first, or None."""
        if not isinstance(frame, pd.DataFrame) or frame.empty:
            return None
        for name in names:
            if name not in frame.index:
                continue
            series = frame.loc[name]
            if isinstance(series, pd.DataFrame):      # a duplicated row label
                series = series.iloc[0]
            series = series.dropna()
            if len(series) == 0:
                continue
            try:
                series = series[~series.index.duplicated()].sort_index(ascending=False)
            except Exception:
                pass
            return series
        return None

    @staticmethod
    def _period_end(label):
        """A column label as an ISO date ("2026-09-30"), or None."""
        try:
            return pd.Timestamp(label).date().isoformat()
        except Exception:
            return None

    def _statement(self, statement, which):
        """One of the statements a trailing figure is read from, or None.

        `statement` is "cashflow" or "income"; `which` is "quarterly", "annual"
        or "trailing". The quarterly income statement and Yahoo's two trailing
        series are not loaded by `fetch_all_data`: each is requested the first
        time it is needed and kept, so a stock whose quarters are all on record
        costs no trailing request at all.
        """
        if statement == "cashflow" and which == "quarterly":
            return self.quarterly_cashflow
        if which == "annual":
            return self.cash_flow if statement == "cashflow" else self.financials
        attribute = {("income", "quarterly"): "quarterly_financials",
                     ("cashflow", "trailing"): "ttm_cashflow",
                     ("income", "trailing"): "ttm_income_stmt"}[(statement, which)]
        cache = self.__dict__.setdefault("_lazy_statements", {})
        if attribute not in cache:
            try:
                frame = getattr(self.ticker, attribute)
            except Exception:
                frame = None
            cache[attribute] = frame if isinstance(frame, pd.DataFrame) else None
        return cache[attribute]

    @classmethod
    def _quarters_on_record(cls, values):
        """What the latest periods of a quarterly row are.

        "consecutive": four quarters in a row, which sum to twelve months.
        "half_years":  the company reports twice a year.
        "incomplete":  a quarter is missing among the four latest, or fewer
                       than four are on record.
        """
        if cls._half_yearly(values):
            return "half_years"
        if len(values) >= 4:
            try:
                span = abs((values.index[0] - values.index[3]).days)
            except Exception:
                span = None
            if span is not None and span <= cls.CONSECUTIVE_QUARTERS_MAX_DAYS:
                return "consecutive"
        return "incomplete"

    def _trailing(self, statement, row_names):
        """One line over the latest twelve months: (value, basis, period end) or None.

        The rule, for every base the models read:

        1. Four consecutive quarters on record: their sum. Basis "ttm", dated
           at the latest of them. Filed quarters that add up to twelve months
           are never replaced by another figure.
        2. A quarter missing among the four latest (Yahoo lacked June 2026 for
           39 of the 503 S&P 500 companies on 20 December 2026), or fewer than
           four on record: Yahoo's own trailing twelve months, which is built
           from year-to-date filings and does not need the missing quarter.
           Taken only when it is dated at the line's latest quarter or later,
           never for an older period. Basis "ttm", dated as Yahoo dates it.
        3. Otherwise the latest fiscal year: basis "annual", dated at the
           fiscal year end. Half-yearly filers always land here, because their
           periods cannot be summed to a year the way quarters can.
        4. No fiscal year on record either: the quarters there are, scaled to
           a year. Basis "annualised".

        Summing the four latest quarters across a gap counts one quarter of
        last year in place of the missing one. Against the companies' filings
        that sum was exact for none of 30 such stocks, the fiscal year for 2
        and Yahoo's trailing figure for 29 (docs/projects/screener/CLAUDE.md,
        "Trailing figures").

        The period end is part of the answer because the two statements do
        not always end together: Yahoo's cash flow statement stopped at March
        or June 2026 for three companies whose income statement ran to
        September. Their figures are each a true twelve months, to different
        dates, and the pages say so.
        """
        if statement == "cashflow" and self.quarterly_cashflow is None:
            self.fetch_all_data()
        if statement == "income" and self.financials is None:
            self.fetch_all_data()

        quarters = self._row(self._statement(statement, "quarterly"), row_names)
        state = self._quarters_on_record(quarters) if quarters is not None else None
        if state == "consecutive":
            return float(quarters.iloc[:4].sum()), "ttm", self._period_end(quarters.index[0])
        if state == "incomplete":
            own = self._row(self._statement(statement, "trailing"), row_names)
            if own is not None:
                try:
                    current = (quarters.index[0] - own.index[0]).days <= self.SAME_PERIOD_MAX_DAYS
                except Exception:
                    current = False
                if current:
                    return float(own.iloc[0]), "ttm", self._period_end(own.index[0])

        annual = self._row(self._statement(statement, "annual"), row_names)
        if annual is not None:
            return float(annual.iloc[0]), "annual", self._period_end(annual.index[0])

        if state == "incomplete":
            return float(quarters.iloc[:4].mean() * 4), "annualised", self._period_end(quarters.index[0])
        return None

    @staticmethod
    def _half_yearly(values):
        """True when the latest periods on record are half-years, not quarters.

        Yahoo sometimes lacks one quarter, which leaves a six-month gap beside
        three-month ones; a company that reports twice a year has no two
        periods closer than five months.
        """
        try:
            gaps = [abs((later - earlier).days)
                    for later, earlier in zip(values.index[:3], values.index[1:4])]
        except Exception:
            return False
        return bool(gaps) and min(gaps) > 150

    def get_trailing_bases(self):
        """The three bases with the period each covers.

            {"ocf": {"value", "basis", "period_end"}, "fcf": {...}, "ni": {...}}

        `value` is in raw currency units and None when unavailable; `basis` is
        "ttm", "annual" or "annualised" (see `_trailing`) and `period_end` the
        ISO date the period ends on, both None with the value. The live API
        and the nightly screener job both read this, so a figure and its label
        cannot differ between the calculator and the stock page.
        """
        def base(found):
            value, basis, period_end = found if found else (None, None, None)
            if not isinstance(value, (int, float)) or value != value:
                return {"value": None, "basis": None, "period_end": None}
            return {"value": float(value), "basis": basis, "period_end": period_end}

        return {"ocf": base(self._operating_cash_flow()),
                "fcf": base(self._free_cash_flow()),
                "ni":  base(self._trailing("income", self.NI_ROWS))}

    def _operating_cash_flow(self):
        """(operating cash flow, basis, period end) or None; net income stands in when the row is absent."""
        return (self._trailing("cashflow", self.OCF_ROWS)
                or self._trailing("cashflow", ('Net Income',)))

    def get_operating_cash_flow_ttm(self):
        """Operating cash flow over the trailing twelve months, else the latest fiscal year; 'N/A' when unavailable."""
        found = self._operating_cash_flow()
        return found[0] if found else 'N/A'

    def get_operating_cash_flow_annual(self):
        """Get operating cash flow from annual data (fallback method)"""
        if self.cash_flow is None:
            self.fetch_all_data()
            
        if self.cash_flow is not None and not self.cash_flow.empty:
            # Look for operating cash flow
            ocf_rows = ['Operating Cash Flow', 'Total Cash From Operating Activities', 
                       'Cash From Operating Activities']
            
            for row_name in ocf_rows:
                if row_name in self.cash_flow.index:
                    # Get most recent year (first column)
                    return self.cash_flow.loc[row_name].iloc[0]
            
            # If not found, try net income as proxy
            if 'Net Income' in self.cash_flow.index:
                return self.cash_flow.loc['Net Income'].iloc[0]
                
        return 'N/A'
    
    def get_operating_cash_flow(self):
        """Get current operating cash flow - prioritizes TTM over annual data"""
        return self.get_operating_cash_flow_ttm()

    def get_net_income_continuing_ops_with_basis(self):
        """(net income from continuing operations, basis); ('N/A', "annual") when unavailable.

        The one net income figure the models use: the Net Income base of the
        DCF on both pages, the loss test and the 1.5x operating cash flow test.
        It is the income statement's line (`NI_ROWS`), over the period
        `_trailing` gives every base, and before minority owners' share.

        A DCF projects the business that remains, so the figure leaves out
        discontinued operations: Martin Marietta's four quarters to September
        2026 were $824M from continuing operations and $2,299M with the gain
        on the business it sold.
        """
        found = self._trailing("income", self.NI_ROWS)
        return (found[0], found[1]) if found else ('N/A', "annual")

    def get_net_income_continuing_ops_ttm(self):
        """Net income from continuing operations: trailing twelve months, else the latest fiscal year."""
        return self.get_net_income_continuing_ops_with_basis()[0]

    def get_total_debt_quarterly(self):
        """Get total debt as Current Debt + Long Term Debt from most recent quarterly balance sheet"""
        if self.quarterly_balance_sheet is None:
            self.fetch_all_data()

        if self.quarterly_balance_sheet is not None and not self.quarterly_balance_sheet.empty:
            current_debt = 0
            long_term_debt = 0

            # Current Debt (short-term portion)
            for row_name in ['Current Debt', 'Current Debt And Capital Lease Obligation',
                             'Short Long Term Debt', 'Current Portion Of Long Term Debt']:
                if row_name in self.quarterly_balance_sheet.index:
                    val = self.quarterly_balance_sheet.loc[row_name].iloc[0]
                    if isinstance(val, (int, float)) and not pd.isna(val):
                        current_debt = val
                    break

            # Long Term Debt
            for row_name in ['Long Term Debt', 'Long Term Debt And Capital Lease Obligation',
                             'Long Term Debt Excl Capital Leases']:
                if row_name in self.quarterly_balance_sheet.index:
                    val = self.quarterly_balance_sheet.loc[row_name].iloc[0]
                    if isinstance(val, (int, float)) and not pd.isna(val):
                        long_term_debt = val
                    break

            if current_debt > 0 or long_term_debt > 0:
                return current_debt + long_term_debt
        
        # Fallback to annual data
        return self.get_total_debt_annual()
    
    def get_total_debt_annual(self):
        """Get total debt from annual balance sheet (fallback method)"""
        if self.balance_sheet is None:
            self.fetch_all_data()
            
        if self.balance_sheet is not None and not self.balance_sheet.empty:
            # Look for total debt variations
            debt_rows = ['Total Debt', 'Total Liabilities', 'Long Term Debt', 'Short Long Term Debt']
            
            for debt_row in debt_rows:
                if debt_row in self.balance_sheet.index:
                    return self.balance_sheet.loc[debt_row].iloc[0]
            
            # Try to calculate total debt from components
            long_term_debt = 0
            short_term_debt = 0
            
            if 'Long Term Debt' in self.balance_sheet.index:
                ltd = self.balance_sheet.loc['Long Term Debt'].iloc[0]
                if isinstance(ltd, (int, float)) and not pd.isna(ltd):
                    long_term_debt = ltd
                    
            current_debt_rows = ['Current Debt', 'Short Long Term Debt']
            for row_name in current_debt_rows:
                if row_name in self.balance_sheet.index:
                    std = self.balance_sheet.loc[row_name].iloc[0]
                    if isinstance(std, (int, float)) and not pd.isna(std):
                        short_term_debt = std
                    break
            
            if long_term_debt or short_term_debt:
                return long_term_debt + short_term_debt
        
        # Final fallback from info
        return self.info.get('totalDebt', 'N/A')
    
    def get_total_debt(self):
        """Get total debt - prioritizes quarterly over annual data"""
        return self.get_total_debt_quarterly()
    
    def get_cash_and_short_term_investments_quarterly(self):
        """Get cash and short-term investments from most recent quarterly balance sheet"""
        if self.quarterly_balance_sheet is None:
            self.fetch_all_data()
            
        if self.quarterly_balance_sheet is not None and not self.quarterly_balance_sheet.empty:
            # Prioritize the consolidated field first (exact field name from Yahoo Finance)
            priority_cash_rows = ['Cash Cash Equivalents And Short Term Investments', 
                                 'Cash, Cash Equivalents & Short Term Investments']
            
            for cash_row in priority_cash_rows:
                if cash_row in self.quarterly_balance_sheet.index:
                    cash_value = self.quarterly_balance_sheet.loc[cash_row].iloc[0]
                    if isinstance(cash_value, (int, float)) and not pd.isna(cash_value):
                        return cash_value
            
            # Fallback to other cash variations
            fallback_cash_rows = ['Cash And Cash Equivalents', 'Cash And Short Term Investments', 
                                'Total Cash', 'Cash And Equivalents', 'Cash']
            
            for cash_row in fallback_cash_rows:
                if cash_row in self.quarterly_balance_sheet.index:
                    cash_value = self.quarterly_balance_sheet.loc[cash_row].iloc[0]
                    if isinstance(cash_value, (int, float)) and not pd.isna(cash_value):
                        return cash_value
        
        # Fallback to annual data
        return self.get_cash_and_short_term_investments_annual()
    
    def get_cash_and_short_term_investments_annual(self):
        """Get cash and short-term investments from annual balance sheet (fallback method)"""
        if self.balance_sheet is None:
            self.fetch_all_data()
            
        if self.balance_sheet is not None and not self.balance_sheet.empty:
            # Prioritize the consolidated field first (exact field name from Yahoo Finance)
            priority_cash_rows = ['Cash Cash Equivalents And Short Term Investments',
                                 'Cash, Cash Equivalents & Short Term Investments']
            
            for cash_row in priority_cash_rows:
                if cash_row in self.balance_sheet.index:
                    cash_value = self.balance_sheet.loc[cash_row].iloc[0]
                    if isinstance(cash_value, (int, float)) and not pd.isna(cash_value):
                        return cash_value
            
            # Fallback to other cash variations
            fallback_cash_rows = ['Cash And Cash Equivalents', 'Cash And Short Term Investments',
                                'Total Cash', 'Cash And Equivalents', 'Cash']
            
            for cash_row in fallback_cash_rows:
                if cash_row in self.balance_sheet.index:
                    cash_value = self.balance_sheet.loc[cash_row].iloc[0]
                    if isinstance(cash_value, (int, float)) and not pd.isna(cash_value):
                        return cash_value
        
        # Final fallback from info
        return self.info.get('totalCash', 'N/A')
    
    def get_cash_and_short_term_investments(self):
        """Get cash and short-term investments - prioritizes quarterly over annual data"""
        return self.get_cash_and_short_term_investments_quarterly()
    
    def _free_cash_flow(self):
        """(free cash flow, basis, period end) or None.

        Yahoo's Free Cash Flow row, or operating cash flow less capital
        spending when both cover the same period.
        """
        if self.cash_flow is None:
            self.fetch_all_data()
        found = self._trailing("cashflow", self.FCF_ROWS)
        if found and found[1] == "ttm":
            return found
        # No trailing Free Cash Flow row: the two lines it is made of, when
        # they give a trailing figure for the same period
        ocf = self._trailing("cashflow", self.OCF_ROWS)
        capex = self._trailing("cashflow", self.CAPEX_ROWS)
        if ocf and capex and ocf[1] == "ttm" and ocf[1:] == capex[1:]:
            return ocf[0] - abs(capex[0]), ocf[1], ocf[2]
        if found:
            return found
        annual = self.get_free_cash_flow_annual()
        if isinstance(annual, (int, float)) and annual == annual:
            return annual, "annual", self._period_end(self.cash_flow.columns[0])
        return None

    def get_free_cash_flow_ttm(self):
        """Free cash flow over the trailing twelve months, or None when only a fiscal year is available."""
        found = self._free_cash_flow()
        return found[0] if found and found[1] == "ttm" else None

    def get_free_cash_flow_with_basis(self):
        """(free cash flow, basis); value is 'N/A' when unavailable."""
        found = self._free_cash_flow()
        return (found[0], found[1]) if found else ('N/A', "annual")

    def get_free_cash_flow(self):
        """Free cash flow — trailing twelve months, else the latest fiscal year."""
        return self.get_free_cash_flow_with_basis()[0]

    def get_free_cash_flow_annual(self):
        """Free cash flow for the latest fiscal year"""
        if self.cash_flow is None:
            self.fetch_all_data()

        if self.cash_flow is not None and not self.cash_flow.empty:
            # Look for free cash flow
            fcf_rows = ['Free Cash Flow', 'Total Cash From Operating Activities']
            
            for row_name in fcf_rows:
                if row_name in self.cash_flow.index:
                    return self.cash_flow.loc[row_name].iloc[0]
                    
            # Calculate FCF = Operating Cash Flow - Capital Expenditures
            try:
                ocf = self.get_operating_cash_flow()
                capex_rows = ['Capital Expenditures', 'Capital Expenditure', 'Capex']
                
                for capex_row in capex_rows:
                    if capex_row in self.cash_flow.index:
                        capex = self.cash_flow.loc[capex_row].iloc[0]
                        if isinstance(ocf, (int, float)) and isinstance(capex, (int, float)):
                            return ocf - abs(capex)  # Capex is usually negative
                        break
            except:
                pass
                
        return 'N/A'

    def get_normalized_free_cash_flow(self, min_periods=3):
        """Normalized FCF = TTM operating cash flow − average capex.

        Smooths a temporary capex surge (e.g. a data-centre build-out) that would
        otherwise depress reported FCF. The average covers every period Yahoo
        provides: the trailing twelve months plus up to four fiscal years.

        Returns a dict (raw currency units, capex as positive numbers) or None
        when there is too little data:
            {"normalized_fcf", "ocf", "avg_capex",
             "capex_periods": [{"period": "TTM" | "FY2025", "capex": float}, ...]}
        """
        if self.cash_flow is None:
            self.fetch_all_data()

        capex_rows = ['Capital Expenditure', 'Capital Expenditures', 'Capex']

        def _capex_series(frame):
            if frame is None or frame.empty:
                return None
            for row_name in capex_rows:
                if row_name in frame.index:
                    return frame.loc[row_name].dropna()
            return None

        ocf = self.get_operating_cash_flow()
        if not isinstance(ocf, (int, float)) or ocf != ocf:  # missing or NaN
            return None

        annual = _capex_series(self.cash_flow)
        if annual is None or len(annual) == 0:
            return None

        periods = []

        # TTM capex, by the rule every trailing figure follows — skipped when
        # the latest quarter is the fiscal year end, because it would then
        # duplicate the latest fiscal year.
        trailing = self._trailing("cashflow", capex_rows)
        if trailing and trailing[1] == "ttm" and trailing[2] != self._period_end(annual.index[0]):
            periods.append({"period": "TTM", "capex": abs(trailing[0])})

        for col, value in annual.items():
            label = f"FY{col.year}" if hasattr(col, "year") else str(col)
            periods.append({"period": label, "capex": abs(float(value))})

        if len(periods) < min_periods:
            return None

        avg_capex = sum(p["capex"] for p in periods) / len(periods)
        return {
            "normalized_fcf": float(ocf) - avg_capex,
            "ocf":            float(ocf),
            "avg_capex":      avg_capex,
            "capex_periods":  periods,
        }

    # ── Market-history multiples ────────────────────────────────────────────
    # A second opinion on value that does not depend on any growth or discount
    # assumption: what the market has typically paid for this company's
    # earnings, sales and book value, applied to today's figures.

    # Fewest fiscal years a "typical" multiple may rest on.
    MULTIPLE_MIN_YEARS = 3
    # Fewest monthly closes (of 12) needed to average a fiscal year's price.
    MULTIPLE_MIN_MONTHS = 9
    # A share count that moves by more than this across the fiscal years on
    # record points at an unrestated split, not at buybacks or issuance.
    MULTIPLE_MAX_SHARE_SWING = 3.0

    def get_monthly_closes(self, years=6):
        """Monthly closing prices, adjusted for splits but not for dividends, or None.

        Dividend-adjusted prices would understate what the market paid in earlier years.
        """
        try:
            history = self.ticker.history(period=f"{years}y", interval="1mo", auto_adjust=False)
            closes = history["Close"].dropna()
            return closes if len(closes) else None
        except Exception:
            return None

    def get_multiple_history(self, shares_now):
        """Typical P/E, P/S and P/B over recent fiscal years, applied to today's figures.

        `shares_now` is the current share count in the units of the quoted line
        (see `get_total_shares_outstanding`). Returns the dict described in
        `_multiple_history`, or None when there is no price history or no statements.
        """
        if self.financials is None:
            self.fetch_all_data()
        try:
            quarterly_financials = self.ticker.quarterly_financials
        except Exception:
            quarterly_financials = None
        return self._multiple_history(
            self.financials, self.balance_sheet,
            quarterly_financials, self.quarterly_balance_sheet,
            self.get_monthly_closes(), shares_now,
        )

    @classmethod
    def _multiple_history(cls, financials, balance_sheet, quarterly_financials,
                          quarterly_balance_sheet, monthly_closes, shares_now):
        """Pure calculation behind `get_multiple_history` (no network).

        For each fiscal year on record: average monthly close over that year,
        divided by the year's earnings, revenue and book value per share. The
        "typical" multiple is the median of those years, which one unusual year
        cannot drag the way it drags a mean. Value = typical multiple × today's
        per-share figure (trailing twelve months, or latest quarter for book value).

        Frames are yfinance statements (newest column first). Returns None when
        nothing can be computed, else:
            {"periods": ["FY2023", ...],            oldest first
             "avg_price": [...],
             "pe": {...}, "ps": {...}, "pb": {...}}
        where each multiple holds
            {"by_period": [float | None, ...], "typical": float | None,
             "years_used": int, "per_share_now": float | None,
             "now_basis": "ttm" | "mrq" | "annual" | None,
             "value": float | None, "reason": None | "too_few_years" | "not_positive_now"}
        """
        def is_num(v):
            return isinstance(v, (int, float)) and v == v

        def row(frame, names):
            if frame is None or getattr(frame, "empty", True):
                return None
            for name in names:
                if name in frame.index:
                    series = frame.loc[name].dropna()
                    if len(series):
                        return series
            return None

        if monthly_closes is None or len(monthly_closes) == 0 or not is_num(shares_now) or shares_now <= 0:
            return None

        revenue = row(financials, ["Total Revenue", "Operating Revenue"])
        income = row(financials, ["Net Income Common Stockholders", "Net Income"])
        avg_shares = row(financials, ["Diluted Average Shares", "Basic Average Shares"])
        equity = row(balance_sheet, ["Stockholders Equity", "Common Stock Equity"])
        end_shares = row(balance_sheet, ["Ordinary Shares Number", "Share Issued"])
        if avg_shares is None:
            avg_shares = end_shares
        if avg_shares is None:
            return None

        # A statement may count shares in different units from the quoted line:
        # depositary receipts, or share classes quoted at a fraction of another
        # (Berkshire reports average shares in B units and period-end shares in
        # A units). Buybacks and issuance never move the ratio far, so only a
        # large gap is treated as a unit, and each row gets its own factor.
        def unit_for(series):
            if series is None:
                return 1.0
            latest = float(series.iloc[0])
            if latest <= 0:
                return 1.0
            ratio = float(shares_now) / latest
            return ratio if (ratio < 0.5 or ratio > 2.0) else 1.0

        avg_unit, end_unit = unit_for(avg_shares), unit_for(end_shares)

        closes = monthly_closes.dropna()
        index = pd.to_datetime(closes.index)
        if getattr(index, "tz", None) is not None:
            index = index.tz_localize(None)
        months = index.to_period("M")
        close_by_month = {}
        for month, value in zip(months, closes.values):
            close_by_month[month] = float(value)   # a later duplicate wins

        def value_at(series, col):
            if series is None or col not in series.index:
                return None
            v = series.loc[col]
            return float(v) if is_num(v) else None

        # Up to four fiscal years, oldest first.
        columns = list(avg_shares.index[:4])[::-1]
        periods, avg_price = [], []
        pe, ps, pb, share_counts = [], [], [], []
        for col in columns:
            try:
                end_month = pd.Timestamp(col).to_period("M")
            except Exception:
                continue
            year_closes = [close_by_month[end_month - k] for k in range(12) if (end_month - k) in close_by_month]
            if len(year_closes) < cls.MULTIPLE_MIN_MONTHS:
                continue
            price = sum(year_closes) / len(year_closes)
            shares = value_at(avg_shares, col)
            if not shares or shares <= 0:
                continue
            shares *= avg_unit
            book_shares = value_at(end_shares, col)
            book_shares = book_shares * end_unit if book_shares and book_shares > 0 else shares

            def multiple(total, count):
                if total is None or total <= 0:
                    return None
                return price / (total / count)

            periods.append(f"FY{pd.Timestamp(col).year}")
            avg_price.append(round(price, 2))
            share_counts.append(shares)
            pe.append(multiple(value_at(income, col), shares))
            ps.append(multiple(value_at(revenue, col), shares))
            pb.append(multiple(value_at(equity, col), book_shares))

        if not periods:
            return None
        if max(share_counts) / min(share_counts) > cls.MULTIPLE_MAX_SHARE_SWING:
            return None

        def trailing_sum(names):
            """(sum of the latest four quarters, "ttm") or (latest fiscal year, "annual")."""
            quarterly = row(quarterly_financials, names)
            if quarterly is not None and len(quarterly) >= 4:
                try:
                    spans_a_year = abs((quarterly.index[0] - quarterly.index[3]).days) <= 300
                except Exception:
                    spans_a_year = True
                if spans_a_year:   # four half-year periods would cover two years
                    return float(quarterly.iloc[:4].sum()), "ttm"
            annual = row(financials, names)
            if annual is not None:
                return float(annual.iloc[0]), "annual"
            return None, None

        income_now, income_basis = trailing_sum(["Net Income Common Stockholders", "Net Income"])
        revenue_now, revenue_basis = trailing_sum(["Total Revenue", "Operating Revenue"])
        q_equity = row(quarterly_balance_sheet, ["Stockholders Equity", "Common Stock Equity"])
        if q_equity is not None:
            equity_now, equity_basis = float(q_equity.iloc[0]), "mrq"
        elif equity is not None:
            equity_now, equity_basis = float(equity.iloc[0]), "annual"
        else:
            equity_now, equity_basis = None, None

        def summarise(by_period, total_now, basis):
            seen = sorted(v for v in by_period if v is not None)
            typical = None
            if len(seen) >= cls.MULTIPLE_MIN_YEARS:
                mid = len(seen) // 2
                typical = seen[mid] if len(seen) % 2 else (seen[mid - 1] + seen[mid]) / 2
            per_share = total_now / float(shares_now) if total_now is not None else None
            value = reason = None
            if typical is None:
                reason = "too_few_years"
            elif per_share is None or per_share <= 0:
                reason = "not_positive_now"
            else:
                value = round(typical * per_share, 2)
            return {
                "by_period":     [round(v, 2) if v is not None else None for v in by_period],
                "typical":       round(typical, 2) if typical is not None else None,
                "years_used":    len(seen),
                "per_share_now": round(per_share, 4) if per_share is not None else None,
                "now_basis":     basis if per_share is not None else None,
                "value":         value,
                "reason":        reason,
            }

        return {
            "periods":   periods,
            "avg_price": avg_price,
            "pe": summarise(pe, income_now, income_basis),
            "ps": summarise(ps, revenue_now, revenue_basis),
            "pb": summarise(pb, equity_now, equity_basis),
        }

    def get_financial_trends(self):
        """
        Extract annual historical trends + TTM for the financial overview charts.

        Returns a dict with:
            years: list of year labels (ints for annual, 'TTM' for trailing twelve months)
            revenue, operating_income, net_income,
            operating_cash_flow, free_cash_flow, stock_based_compensation,
            cash_and_st_investments, total_debt, net_accounts_receivable:
                parallel lists of floats in millions (None if missing).

        Annual columns come from .financials / .cash_flow / .balance_sheet
        (most recent first in yfinance; reversed here to oldest-first).
        TTM is appended as the final point when quarterly data is available
        (sum of last 4 quarters for flow items; most recent quarter for stock items).
        """
        if self.financials is None:
            self.fetch_all_data()

        def _pick_row(frame, candidates):
            if frame is None or frame.empty:
                return None
            for name in candidates:
                if name in frame.index:
                    return frame.loc[name]
            return None

        def _annual_series(frame, candidates):
            row = _pick_row(frame, candidates)
            if row is None:
                return [], []
            row = row.dropna()
            if row.empty:
                return [], []
            # yfinance returns most-recent-first; reverse to oldest-first
            row = row.iloc[::-1]
            years = []
            values = []
            for col, val in row.items():
                try:
                    year = int(pd.Timestamp(col).year)
                except Exception:
                    continue
                if isinstance(val, (int, float)) and not pd.isna(val):
                    years.append(year)
                    values.append(float(val) / 1_000_000)
                else:
                    years.append(year)
                    values.append(None)
            return years, values

        def _ttm_sum(frame, candidates):
            """Sum last 4 quarters for a flow-statement row (in millions)."""
            row = _pick_row(frame, candidates)
            if row is None:
                return None
            row = row.dropna()
            if len(row) < 4:
                return None
            total = row.iloc[:4].sum()
            if pd.isna(total):
                return None
            return float(total) / 1_000_000

        def _latest_quarter(frame, candidates):
            """Most recent quarterly value for a balance-sheet row (in millions)."""
            row = _pick_row(frame, candidates)
            if row is None:
                return None
            row = row.dropna()
            if row.empty:
                return None
            val = row.iloc[0]
            if pd.isna(val):
                return None
            return float(val) / 1_000_000

        def _total_debt_from_bs(frame):
            """Sum current + long-term debt from a balance sheet frame."""
            cur = _pick_row(frame, [
                'Current Debt', 'Current Debt And Capital Lease Obligation',
                'Short Long Term Debt', 'Current Portion Of Long Term Debt',
            ])
            lt = _pick_row(frame, [
                'Long Term Debt', 'Long Term Debt And Capital Lease Obligation',
                'Long Term Debt Excl Capital Leases',
            ])
            total_alt = _pick_row(frame, ['Total Debt'])
            if total_alt is not None:
                series = total_alt.dropna()
                if not series.empty:
                    # Convert to millions column-by-column
                    series = series.iloc[::-1]
                    out_years, out_vals = [], []
                    for col, v in series.items():
                        try:
                            out_years.append(int(pd.Timestamp(col).year))
                        except Exception:
                            continue
                        out_vals.append(float(v) / 1_000_000 if isinstance(v, (int, float)) and not pd.isna(v) else None)
                    return out_years, out_vals
            # Otherwise sum current + long-term
            if cur is None and lt is None:
                return [], []
            dates = set()
            if cur is not None:
                dates.update(cur.dropna().index)
            if lt is not None:
                dates.update(lt.dropna().index)
            # Sort ascending
            dates = sorted(dates)
            years, values = [], []
            for d in dates:
                try:
                    years.append(int(pd.Timestamp(d).year))
                except Exception:
                    continue
                c_val = 0.0
                l_val = 0.0
                if cur is not None and d in cur.index and isinstance(cur.loc[d], (int, float)) and not pd.isna(cur.loc[d]):
                    c_val = float(cur.loc[d])
                if lt is not None and d in lt.index and isinstance(lt.loc[d], (int, float)) and not pd.isna(lt.loc[d]):
                    l_val = float(lt.loc[d])
                total = c_val + l_val
                values.append(total / 1_000_000 if total else None)
            return years, values

        # ── Annual series from the three primary frames ─────────────────────
        rev_years, rev_vals = _annual_series(self.financials, [
            'Total Revenue', 'Revenue', 'Operating Revenue',
        ])
        op_years, op_vals = _annual_series(self.financials, [
            'Operating Income', 'Operating Income Loss',
        ])
        ni_years, ni_vals = _annual_series(self.financials, [
            'Net Income', 'Net Income Common Stockholders',
            'Net Income From Continuing Operations',
        ])

        ocf_years, ocf_vals = _annual_series(self.cash_flow, [
            'Operating Cash Flow', 'Total Cash From Operating Activities',
            'Cash From Operating Activities',
        ])
        fcf_years, fcf_vals = _annual_series(self.cash_flow, ['Free Cash Flow'])
        # If FCF row missing, derive from OCF - CapEx
        if not fcf_years and self.cash_flow is not None and not self.cash_flow.empty:
            capex_row = _pick_row(self.cash_flow, [
                'Capital Expenditure', 'Capital Expenditures', 'Capex',
            ])
            if capex_row is not None and ocf_years:
                capex_row = capex_row.iloc[::-1]
                fcf_years = list(ocf_years)
                fcf_vals = []
                for yr, ocf_v in zip(ocf_years, ocf_vals):
                    capex_v = None
                    # Find matching year column
                    for col, v in capex_row.items():
                        try:
                            if int(pd.Timestamp(col).year) == yr:
                                if isinstance(v, (int, float)) and not pd.isna(v):
                                    capex_v = float(v) / 1_000_000
                                break
                        except Exception:
                            continue
                    if ocf_v is None or capex_v is None:
                        fcf_vals.append(None)
                    else:
                        fcf_vals.append(ocf_v - abs(capex_v))

        sbc_years, sbc_vals = _annual_series(self.cash_flow, [
            'Stock Based Compensation', 'Stock Based Compensation Expense',
        ])

        cash_years, cash_vals = _annual_series(self.balance_sheet, [
            'Cash Cash Equivalents And Short Term Investments',
            'Cash, Cash Equivalents & Short Term Investments',
            'Cash And Cash Equivalents',
            'Cash And Short Term Investments',
            'Total Cash', 'Cash And Equivalents', 'Cash',
        ])
        debt_years, debt_vals = _total_debt_from_bs(self.balance_sheet)
        ar_years, ar_vals = _annual_series(self.balance_sheet, [
            'Accounts Receivable', 'Net Accounts Receivable', 'Receivables',
            'Gross Accounts Receivable',
        ])

        # ── Union of all observed years, sorted ascending ───────────────────
        all_years = sorted(set(
            rev_years + op_years + ni_years +
            ocf_years + fcf_years + sbc_years +
            cash_years + debt_years + ar_years
        ))

        def _align(yrs, vals):
            lookup = dict(zip(yrs, vals))
            return [lookup.get(y) for y in all_years]

        revenue = _align(rev_years, rev_vals)
        operating_income = _align(op_years, op_vals)
        net_income = _align(ni_years, ni_vals)
        operating_cash_flow = _align(ocf_years, ocf_vals)
        free_cash_flow = _align(fcf_years, fcf_vals)
        stock_based_compensation = _align(sbc_years, sbc_vals)
        cash_and_st_investments = _align(cash_years, cash_vals)
        total_debt = _align(debt_years, debt_vals)
        net_accounts_receivable = _align(ar_years, ar_vals)

        years = list(all_years)

        # ── TTM column (last 4 quarters / most recent quarter) ──────────────
        ttm_rev = _ttm_sum(self.ticker.quarterly_financials if hasattr(self.ticker, 'quarterly_financials') else None, [
            'Total Revenue', 'Revenue', 'Operating Revenue',
        ])
        ttm_op = _ttm_sum(self.ticker.quarterly_financials if hasattr(self.ticker, 'quarterly_financials') else None, [
            'Operating Income', 'Operating Income Loss',
        ])
        # The three bases the models read: the chart's TTM point is the figure
        # the valuation uses, and is left out when that figure is a fiscal year.
        bases = self.get_trailing_bases()

        def _base_ttm(key):
            base = bases[key]
            return base["value"] / 1_000_000 if base["basis"] == "ttm" else None

        ttm_ni, ttm_ocf, ttm_fcf = _base_ttm("ni"), _base_ttm("ocf"), _base_ttm("fcf")
        ttm_sbc = _ttm_sum(self.quarterly_cashflow, [
            'Stock Based Compensation', 'Stock Based Compensation Expense',
        ])

        ttm_cash = _latest_quarter(self.quarterly_balance_sheet, [
            'Cash Cash Equivalents And Short Term Investments',
            'Cash, Cash Equivalents & Short Term Investments',
            'Cash And Cash Equivalents',
            'Cash And Short Term Investments',
            'Total Cash', 'Cash And Equivalents', 'Cash',
        ])
        # Total debt TTM (most recent quarter, sum of components)
        q_cur = _latest_quarter(self.quarterly_balance_sheet, [
            'Current Debt', 'Current Debt And Capital Lease Obligation',
            'Short Long Term Debt', 'Current Portion Of Long Term Debt',
        ]) or 0.0
        q_lt = _latest_quarter(self.quarterly_balance_sheet, [
            'Long Term Debt', 'Long Term Debt And Capital Lease Obligation',
            'Long Term Debt Excl Capital Leases',
        ]) or 0.0
        ttm_debt_total = _latest_quarter(self.quarterly_balance_sheet, ['Total Debt'])
        if ttm_debt_total is None:
            ttm_debt = (q_cur + q_lt) if (q_cur or q_lt) else None
        else:
            ttm_debt = ttm_debt_total
        ttm_ar = _latest_quarter(self.quarterly_balance_sheet, [
            'Accounts Receivable', 'Net Accounts Receivable', 'Receivables',
            'Gross Accounts Receivable',
        ])

        have_ttm = any(v is not None for v in [
            ttm_rev, ttm_op, ttm_ni, ttm_ocf, ttm_fcf, ttm_sbc,
            ttm_cash, ttm_debt, ttm_ar,
        ])
        if have_ttm:
            years.append('TTM')
            revenue.append(ttm_rev)
            operating_income.append(ttm_op)
            net_income.append(ttm_ni)
            operating_cash_flow.append(ttm_ocf)
            free_cash_flow.append(ttm_fcf)
            stock_based_compensation.append(ttm_sbc)
            cash_and_st_investments.append(ttm_cash)
            total_debt.append(ttm_debt)
            net_accounts_receivable.append(ttm_ar)

        return {
            'years': years,
            'revenue': revenue,
            'operating_income': operating_income,
            'net_income': net_income,
            'operating_cash_flow': operating_cash_flow,
            'free_cash_flow': free_cash_flow,
            'stock_based_compensation': stock_based_compensation,
            'cash_and_st_investments': cash_and_st_investments,
            'total_debt': total_debt,
            'net_accounts_receivable': net_accounts_receivable,
        }

    def get_financial_ratios(self):
        """Get key financial ratios"""
        if not self.info:
            self.fetch_all_data()
            
        return {
            'pe_ratio': self.info.get('trailingPE', 'N/A'),
            'forward_pe': self.info.get('forwardPE', 'N/A'),
            'peg_ratio': self.info.get('pegRatio', 'N/A'),
            'price_to_book': self.info.get('priceToBook', 'N/A'),
            'price_to_sales': self.info.get('priceToSalesTrailing12Months', 'N/A'),
            'debt_to_equity': self.info.get('debtToEquity', 'N/A'),
            'roe': self.info.get('returnOnEquity', 'N/A'),
            'roa': self.info.get('returnOnAssets', 'N/A')
        }
    
    def estimate_growth_rates(self):
        """Estimate historical growth rates for EPS and cash flow"""
        try:
            if self.financials is None or self.cash_flow is None:
                self.fetch_all_data()
            
            growth_rates = {}
            
            # EPS Growth Rate (using net income as proxy)
            if self.financials is not None and not self.financials.empty:
                if 'Net Income' in self.financials.index:
                    net_incomes = self.financials.loc['Net Income'].dropna()
                    if len(net_incomes) >= 2:
                        # Calculate compound annual growth rate
                        years = len(net_incomes) - 1
                        start_value = net_incomes.iloc[-1]
                        end_value = net_incomes.iloc[0]
                        
                        if start_value > 0 and end_value > 0:
                            eps_growth = ((end_value / start_value) ** (1/years)) - 1
                            growth_rates['eps_growth'] = eps_growth
            
            # Cash Flow Growth Rate
            if self.cash_flow is not None and not self.cash_flow.empty:
                ocf_rows = ['Operating Cash Flow', 'Total Cash From Operating Activities']
                for row_name in ocf_rows:
                    if row_name in self.cash_flow.index:
                        cash_flows = self.cash_flow.loc[row_name].dropna()
                        if len(cash_flows) >= 2:
                            years = len(cash_flows) - 1
                            start_value = cash_flows.iloc[-1]
                            end_value = cash_flows.iloc[0]
                            
                            if start_value > 0 and end_value > 0:
                                cf_growth = ((end_value / start_value) ** (1/years)) - 1
                                growth_rates['cash_flow_growth'] = cf_growth
                        break
            
            # Use analyst estimates as fallback
            if not growth_rates and self.info:
                growth_rates['eps_growth'] = self.info.get('earningsGrowth', 0.05)  # Default 5%
                growth_rates['cash_flow_growth'] = self.info.get('revenueGrowth', 0.05)  # Default 5%
            
            return growth_rates
            
        except Exception as e:
            print(f"Error calculating growth rates: {e}")
            return {'eps_growth': 0.05, 'cash_flow_growth': 0.05}  # Default 5%
    
    def get_risk_free_rate(self):
        """Get current risk-free rate (10-year Treasury)"""
        try:
            treasury = yf.Ticker("^TNX")  # 10-year Treasury
            hist = treasury.history(period="1d")
            if not hist.empty:
                return hist['Close'].iloc[-1] / 100  # Convert percentage to decimal
        except:
            pass
        
        return 0.045  # Default 4.5%
    
    def estimate_discount_rate(self):
        """Estimate appropriate discount rate using CAPM"""
        try:
            if not self.info:
                self.fetch_all_data()
            
            risk_free_rate = self.get_risk_free_rate()
            beta = self.info.get('beta', 1.0)
            market_risk_premium = 0.06  # Typical market risk premium
            
            discount_rate = risk_free_rate + (beta * market_risk_premium)
            
            # Ensure reasonable bounds (4% - 15%)
            return max(0.04, min(0.15, discount_rate))
            
        except:
            return 0.08  # Default 8%
    
    def print_summary(self):
        """Print summary of all fetched data"""
        if not self.info:
            if not self.fetch_all_data():
                print("Failed to fetch data")
                return
        
        print(f"\n=== {self.symbol} - Financial Data Summary ===")
        print(f"Company: {self.info.get('longName', 'N/A')}")
        print(f"Sector: {self.info.get('sector', 'N/A')}")
        print(f"Industry: {self.info.get('industry', 'N/A')}")
        print(f"Current Price: ${self.get_current_price()}")
        print(f"Market Cap: ${self.info.get('marketCap', 'N/A'):,}" if isinstance(self.info.get('marketCap'), (int, float)) else f"Market Cap: {self.info.get('marketCap', 'N/A')}")
        
        print(f"\n--- Key Inputs for IV Calculation ---")
        print(f"Shares Outstanding: {self.get_shares_outstanding():,}" if isinstance(self.get_shares_outstanding(), (int, float)) else f"Shares Outstanding: {self.get_shares_outstanding()}")
        print(f"Current EPS: ${self.get_current_eps()}")
        
        ocf = self.get_operating_cash_flow()
        print(f"Operating Cash Flow: ${ocf/1e6:.1f}M" if isinstance(ocf, (int, float)) else f"Operating Cash Flow: {ocf}")
        
        fcf = self.get_free_cash_flow()
        print(f"Free Cash Flow: ${fcf/1e6:.1f}M" if isinstance(fcf, (int, float)) else f"Free Cash Flow: {fcf}")
        
        growth_rates = self.estimate_growth_rates()
        print(f"Estimated EPS Growth: {growth_rates.get('eps_growth', 0)*100:.1f}%")
        print(f"Estimated CF Growth: {growth_rates.get('cash_flow_growth', 0)*100:.1f}%")
        print(f"Estimated Discount Rate: {self.estimate_discount_rate()*100:.1f}%")
        
        ratios = self.get_financial_ratios()
        print(f"\n--- Key Ratios ---")
        print(f"P/E Ratio: {ratios['pe_ratio']}")
        print(f"P/B Ratio: {ratios['price_to_book']}")
        print(f"ROE: {ratios['roe']}")


def market_multiples(fetcher, shares_now, reporting_currency=None, trading_currency=None):
    """Market-history multiples in the one shape every reader gets.

    The live API (`multiples` in /api/fetch-stock) and the nightly snapshot (each
    record's `multiples`) both carry this, and docs/shared/model-comparison.js
    reads it on both pages:

        {"available": True, ...the dict from `get_multiple_history`}
        {"available": False, "reason": "currency" | "history"}

    "currency": the statements and the share price are known to be in different
    currencies, so nothing is requested; each year's multiple would carry that
    year's exchange rate. "history": nothing could be computed, whether for lack
    of prices, lack of statements or a failed request.

    `fetcher` is a YahooFinanceFetcher, or anything with `get_multiple_history`.
    """
    if reporting_currency and trading_currency and reporting_currency != trading_currency:
        return {"available": False, "reason": "currency"}
    try:
        history = fetcher.get_multiple_history(shares_now)
    except Exception:
        history = None
    return dict(history, available=True) if history else {"available": False, "reason": "history"}


def main():
    """Test the fetcher with a sample stock"""
    symbol = input("Enter stock symbol (e.g., AAPL): ").strip()
    
    fetcher = YahooFinanceFetcher(symbol)
    fetcher.print_summary()

if __name__ == "__main__":
    main()