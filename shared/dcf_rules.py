"""Model rules shared by every tool that runs the 20-year DCF.

The nightly screener (scripts/fetch_sp500.py) and the calculator API
(api_server.py) import from here, and both publish MODEL_RULES in their JSON
so the pages read the same numbers instead of hard-coding their own.
"""

# Years 1-5 growth is capped here before it enters the DCF. Analyst and FinViz
# estimates above this compound into valuations many times the share price.
# There is deliberately no floor: a shrinking company should be valued as one.
GROWTH_CAP_PCT = 25.0

# A cash-flow DCF does not fit every business.
#   - Banks, insurers and asset managers: operating cash flow is dominated by
#     deposits, claims and client money, and debt is raw material rather than
#     financing. They are valued on net income with no debt or cash adjustment.
#   - REITs: the meaningful figure is funds from operations, which the free data
#     sources do not provide. They are not rated. This is decided by industry,
#     not sector: the Real Estate sector also holds ordinary companies such as
#     brokers and data providers, which a cash-flow DCF handles fine.
EARNINGS_BASIS_SECTORS = ("Financial Services",)
NOT_RATED_INDUSTRY_PREFIXES = {"REIT": "reit"}

# The model discounts cash coming in. When the figure it would start from is
# negative it has only outflows to discount, and the result (twenty years of
# them, less debt) is not an estimate of anything. Such a stock is not rated.
# The screener does not move to another base to get a number: the base was
# chosen for a reason, and the stock page's model comparison already shows
# what each of the others gives.
#   - 'negative_earnings': a loss-maker whose free cash flow is negative or
#     missing too, or a financial company with no profit to discount.
#   - 'negative_cash_flow': a profitable company whose selected cash flow is
#     negative. Typically free cash flow at a utility that spends more on its
#     network than it takes in, or operating cash flow absorbed by inventory.

# A result this far from the market price says more about the inputs than the
# stock. It is still published, but flagged and kept out of the default ranking.
PLAUSIBLE_MAX_PRICE_MULTIPLE = 3.0
PLAUSIBLE_MIN_PRICE_MULTIPLE = round(1 / 3, 4)

MODEL_RULES = {
    "growth_cap_pct": GROWTH_CAP_PCT,
    "earnings_basis_sectors": list(EARNINGS_BASIS_SECTORS),
    "not_rated_industry_prefixes": NOT_RATED_INDUSTRY_PREFIXES,
    "plausible_max_price_multiple": PLAUSIBLE_MAX_PRICE_MULTIPLE,
    "plausible_min_price_multiple": PLAUSIBLE_MIN_PRICE_MULTIPLE,
}


def not_rated_reason(industry):
    """Why an industry is not rated (e.g. 'reit'), or None if it is."""
    for prefix, reason in NOT_RATED_INDUSTRY_PREFIXES.items():
        if industry and industry.startswith(prefix):
            return reason
    return None


def sector_basis(sector, industry=None):
    """How a company is valued: 'cash_flow', 'earnings' or 'not_rated'."""
    if not_rated_reason(industry):
        return "not_rated"
    if sector in EARNINGS_BASIS_SECTORS:
        return "earnings"
    return "cash_flow"


def base_not_rated_reason(basis, base_m, negative_earnings=False):
    """Why the selected base cannot be discounted, or None when it can.

    base_m is the figure the DCF would start from, in millions: net income for
    a company valued on earnings, otherwise the selected cash flow. Returns
    'negative_earnings', 'negative_cash_flow' or None. A missing figure is not
    a reason here; the valuation then fails for want of data.
    """
    if basis == "earnings":
        return "negative_earnings" if base_m is not None and base_m <= 0 else None
    if basis != "cash_flow":
        return None
    if negative_earnings and (base_m is None or base_m < 0):
        return "negative_earnings"
    if base_m is not None and base_m < 0:
        return "negative_cash_flow"
    return None


def rate_result(basis, intrinsic_value, price, industry=None, base_reason=None):
    """Return (rating, reason) for a valuation.

    rating is 'rated', 'low_confidence' or 'not_rated'; reason is None when rated.
    base_reason is base_not_rated_reason()'s answer for the stock.
    """
    if basis == "not_rated":
        return "not_rated", not_rated_reason(industry) or "industry"
    if base_reason:
        return "not_rated", base_reason
    if intrinsic_value is None or price is None or price <= 0:
        return "not_rated", "no_data"
    if intrinsic_value <= 0:
        return "low_confidence", "negative_value"
    if intrinsic_value > price * PLAUSIBLE_MAX_PRICE_MULTIPLE:
        return "low_confidence", "above_price_multiple"
    if intrinsic_value < price * PLAUSIBLE_MIN_PRICE_MULTIPLE:
        return "low_confidence", "below_price_multiple"
    return "rated", None


def apply_growth_cap(growth_pct):
    """Return (rate to use in the DCF, whether the cap changed it).

    growth_pct is a percentage (13.12 means 13.12%). None passes through.
    """
    if growth_pct is None:
        return None, False
    if growth_pct > GROWTH_CAP_PCT:
        return GROWTH_CAP_PCT, True
    return growth_pct, False
