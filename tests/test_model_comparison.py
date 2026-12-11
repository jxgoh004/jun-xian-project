"""Model comparison chart (docs/shared/model-comparison.js).

Every model's value per share against the price: the 20-year DCF on four cash
flow bases, and the company's own median P/E, P/S and P/B applied to today's
figures. One module draws it on two pages: the calculator, from the live API,
and the screener's stock page, from the nightly snapshot alone.

Covers the rows and the reasons a row has no value, the screener's rules for a
snapshot record (financial companies, REITs, low-confidence values, loss-makers,
records written before the snapshot carried the new fields), agreement with the
Python DCF on every snapshot record, the words the calculator keeps for itself,
and that both pages load the one module. The JavaScript runs under Node; nothing
here touches the network.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.fetch_sp500 import MULTIPLES_NOT_FETCHED, calculate_intrinsic_value, value_stock

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "docs" / "shared" / "model-comparison.js"
STYLES = ROOT / "docs" / "shared" / "model-comparison.css"
CALCULATOR = ROOT / "docs" / "projects" / "calculator" / "index.html"
STOCK_PAGE = ROOT / "docs" / "projects" / "screener" / "stock.html"
SNAPSHOT = ROOT / "docs" / "projects" / "screener" / "data.json"

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

# The Python DCF rounds to the cent; the JavaScript one does not.
CENT = 0.006

BASES = ["ocf", "fcf", "nfcf", "ni"]
ROW_ORDER = BASES + ["pe", "ps", "pb"]
NOT_YET = "not in the nightly snapshot yet"

# The `multiples` field as the API and the snapshot carry it: P/E on three
# profitable years, P/S on four, P/B with too little history to have a value.
MULTIPLES = {
    "available": True,
    "periods": ["FY2022", "FY2023", "FY2024", "FY2025"],
    "avg_price": [50.0, 60.0, 80.0, 100.0],
    "pe": {"by_period": [20.0, 24.0, None, 30.0], "typical": 24.0, "years_used": 3,
           "per_share_now": 5.0, "now_basis": "ttm", "value": 120.0, "reason": None},
    "ps": {"by_period": [4.0, 5.0, 6.0, 7.0], "typical": 5.5, "years_used": 4,
           "per_share_now": 16.0, "now_basis": "ttm", "value": 88.0, "reason": None},
    "pb": {"by_period": [None, None, 3.0, 4.0], "typical": None, "years_used": 2,
           "per_share_now": 30.0, "now_basis": "mrq", "value": None, "reason": "too_few_years"},
}


def _node(body, payload=None):
    """Run `body` under Node with `MC` (the module) loaded and `input` holding the payload; return what it prints, parsed."""
    script = (
        f"const MC = require({json.dumps(str(MODULE))});\n"
        "const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
        f"{body}\n"
    )
    done = subprocess.run(["node", "-e", script], input=json.dumps(payload), capture_output=True,
                          text=True, encoding="utf-8", check=True)
    return json.loads(done.stdout)


# What the tests read back for one chart: its rows, its headline figures and its markup.
DRAW = """
function draw(input, text) {
  const model = MC.build(input);
  if (!model) return null;
  const html = MC.render(model, text);
  return {
    rows: model.rows.map(r => ({ group: r.group, key: r.key, name: r.name, active: r.active === true,
      value: r.value, how: r.how, lines: r.lines, figure: r.figure, gap: r.gap, gapClass: r.gapClass,
      switchable: r.switchable === true })),
    summary: model.summary, axisMax: model.axisMax, at: model.at, price: model.price,
    html,
    words: html.replace(/<[^>]*>/g, ' ').replace(/\\s+/g, ' ').trim(),
  };
}
"""


def _build(inputs):
    """Draw several `build` inputs in one Node process: {name: chart or None}."""
    return _node(DRAW + "const out = {};\n"
                 "for (const name of Object.keys(input)) out[name] = draw(input[name]);\n"
                 "console.log(JSON.stringify(out));", inputs)


def _from_snapshot(stocks, rules=None):
    """Draw several snapshot records the way the stock page does: {name: chart or None}."""
    return _node(DRAW + "const out = {};\n"
                 "for (const name of Object.keys(input.stocks)) {\n"
                 "  const s = input.stocks[name];\n"
                 "  out[name] = draw(MC.fromSnapshot(s, input.rules), MC.snapshotText(s));\n"
                 "  if (out[name]) out[name].hint = MC.snapshotText(s).dcfHint;\n"
                 "}\n"
                 "console.log(JSON.stringify(out));",
                 {"stocks": stocks, "rules": rules or {"plausible_max_price_multiple": 3.0}})


def _rows(chart):
    return {row["key"]: row for row in chart["rows"]}


def _input(**dcf):
    """A `build` input for an ordinary company at $100 a share."""
    base = {"bases": {"ocf": 5000.0, "fcf": 4000.0, "nfcf": 4200.0, "ni": 3500.0}, "active": "ocf",
            "g1": 0.10, "g2": 0.05, "g3": 0.04, "r": 0.0626, "debt": 6000.0, "cash": 2000.0,
            "shares": 500.0, "exchangeRate": 1}
    base.update(dcf)
    return {"price": 100.0, "sym": "$", "maxMultiple": 3, "dcf": base, "history": {"multiples": MULTIPLES}}


def _python_dcf(cash_flow, record=None, **changes):
    """The nightly job's value per share for one cash flow base."""
    args = {"growth": 10.0, "rate": 6.26, "shares": 500.0, "debt": 6000.0, "cash": 2000.0}
    args.update(changes)
    value, _ = calculate_intrinsic_value(cash_flow, args["growth"], args["rate"], args["shares"],
                                         args["debt"], args["cash"])
    return value


def _record(**changes):
    """A snapshot record as the nightly job writes it: the figures given, valued by the job's own rules."""
    stock = {
        "ticker": "TEST", "company_name": "Test Co", "sector": "Technology", "industry": "Software",
        "current_price": 100.0, "method": "ocf",
        "ocf_m": 5000.0, "fcf_m": 4000.0, "normalized_fcf_m": 4200.0, "ni_ttm_m": 3500.0,
        "debt_m": 6000.0, "cash_m": 2000.0, "shares_outstanding_m": 500.0,
        "growth_1_5_pct": 10.0, "growth_applied_pct": 10.0, "growth_capped": False,
        "discount_rate_pct": 6.26, "multiples": MULTIPLES,
    }
    stock.update(changes)
    loss = stock["ni_ttm_m"] is not None and stock["ni_ttm_m"] < 0
    stock.update(value_stock(
        sector=stock["sector"], industry=stock["industry"], method=stock["method"],
        ocf_m=stock["ocf_m"], fcf_m=stock["fcf_m"], ni_m=stock["ni_ttm_m"],
        growth_applied_pct=stock["growth_applied_pct"], discount_rate_pct=stock["discount_rate_pct"],
        shares_millions=stock["shares_outstanding_m"], debt_m=stock["debt_m"], cash_m=stock["cash_m"],
        current_price=stock["current_price"],
        negative_earnings=loss,
    ))
    return stock


# ── The rows ────────────────────────────────────────────────────────────────

@needs_node
def test_seven_rows_in_a_fixed_order_each_with_a_value_or_a_reason():
    chart = _build({"company": _input()})["company"]
    assert [row["key"] for row in chart["rows"]] == ROW_ORDER
    assert [row["group"] for row in chart["rows"]] == ["dcf"] * 4 + ["history"] * 3
    for row in chart["rows"]:
        assert row["how"], row["key"]
        assert (row["value"] is None) == (row["figure"] == "—"), row["key"]

    rows = _rows(chart)
    # The same 20-year DCF on each cash flow base, as the nightly job computes it
    for key, cash_flow in (("ocf", 5000.0), ("fcf", 4000.0), ("nfcf", 4200.0), ("ni", 3500.0)):
        assert rows[key]["value"] == pytest.approx(_python_dcf(cash_flow), abs=CENT)
        assert rows[key]["lines"][1] == "growing 10.00%, 5.00%, then 4.00% a year"
        assert rows[key]["lines"][2] == "discounted at 6.26%, less debt, plus cash"
    assert [key for key in ROW_ORDER if rows[key]["active"]] == ["ocf"]

    # The company's own median multiple times today's per-share figure
    assert rows["pe"]["value"] == 120.0 and rows["pe"]["how"] == "24.0× × $5.00 a share"
    assert rows["pe"]["lines"][1] == "FY2022 20.0× · FY2023 24.0× · FY2024 — · FY2025 30.0×"
    assert rows["ps"]["value"] == 88.0
    assert rows["pb"]["value"] is None and rows["pb"]["how"] == "fewer than 3 years of positive book value"

    # Price against each value: green when the price is below it, red when above
    assert (rows["pe"]["gap"], rows["pe"]["gapClass"]) == ("price 16.7% below", "below")
    assert (rows["ps"]["gap"], rows["ps"]["gapClass"]) == ("price 13.6% above", "above")


@needs_node
def test_a_cash_flow_row_without_a_value_says_why():
    charts = _build({
        "gaps": _input(bases={"ocf": 5000.0, "fcf": -812.0, "nfcf": None, "ni": 100.0},
                       missing={"nfcf": "needs live data"}),
        "plain": _input(bases={"ocf": 5000.0, "fcf": None, "nfcf": 4200.0, "ni": 3500.0}),
        "bank": _input(financial=True, active="ni", debt=0, cash=0, noNetDebt=True),
        "bank_other_words": _input(financial=True, financialWhy="not used for financial companies", active="ni"),
        "withheld": _input(why="not used for REITs"),
    })
    gaps = _rows(charts["gaps"])
    assert gaps["fcf"]["how"] == "negative (−$812M), so a DCF does not apply"
    assert gaps["nfcf"]["how"] == "needs live data"                       # the page's own words
    assert gaps["ni"]["how"] == "from $100M a year: below zero after debt"   # debt outweighs the cash flows
    assert all(gaps[key]["value"] is None for key in ("fcf", "nfcf", "ni"))
    assert _rows(charts["plain"])["fcf"]["how"] == "no figure available"

    bank = _rows(charts["bank"])
    assert [key for key in BASES if bank[key]["value"] is not None] == ["ni"]
    assert bank["ni"]["value"] == pytest.approx(_python_dcf(3500.0, debt=0, cash=0), abs=CENT)
    assert bank["ni"]["lines"][2] == "discounted at 6.26%, with no debt or cash adjustment"
    assert {bank[key]["how"] for key in ("ocf", "fcf", "nfcf")} == {"not used for banks and insurers"}
    assert _rows(charts["bank_other_words"])["ocf"]["how"] == "not used for financial companies"

    # A whole family withheld: no row has a value and none is marked as the basis
    withheld = _rows(charts["withheld"])
    assert {withheld[key]["how"] for key in BASES} == {"not used for REITs"}
    assert not any(withheld[key]["active"] or withheld[key]["value"] for key in BASES)
    assert withheld["pe"]["value"] == 120.0          # the market-history rows do not depend on it


@needs_node
def test_a_market_history_row_without_a_value_says_why():
    def history(multiples, why=None):
        chart = _input()
        chart["history"] = {"multiples": multiples, "why": why} if why else {"multiples": multiples}
        return chart

    no_earnings = dict(MULTIPLES, pe=dict(MULTIPLES["pe"], value=None, per_share_now=-1.5, reason="not_positive_now"))
    charts = _build({
        "loss": history(no_earnings),
        "currency": history({"available": False, "reason": "currency"}),
        "history": history({"available": False, "reason": "history"}),
        "not_fetched": history(dict(MULTIPLES_NOT_FETCHED)),
        "none": history(None),
        "page": history(MULTIPLES, why="needs live data"),
    })
    assert _rows(charts["loss"])["pe"]["how"] == "earnings are negative today"
    assert _rows(charts["loss"])["ps"]["value"] == 88.0

    said = {}
    for name in ("currency", "history", "not_fetched", "none", "page"):
        rows = _rows(charts[name])
        assert all(rows[key]["value"] is None for key in ("pe", "ps", "pb")), name
        reasons = {rows[key]["how"] for key in ("pe", "ps", "pb")}
        assert len(reasons) == 1, name
        said[name] = reasons.pop()
    assert said["currency"] == "statements and share price are in different currencies"
    assert said["history"] == "not enough price or statement history"
    assert said["none"] == "no market history on record"
    assert said["page"] == "needs live data"          # a page's own reason comes first
    # Every reason the pipeline can write has its own words (scripts/fetch_sp500.py, market_multiples)
    assert said["not_fetched"] == "not fetched in the latest nightly run"
    assert len(set(said.values())) == len(said)


@needs_node
def test_nothing_to_compare_draws_nothing():
    empty = _input(bases={"ocf": None, "fcf": None, "nfcf": None, "ni": -5.0})
    empty["history"] = {"multiples": None}
    assert _build({"empty": empty})["empty"] is None


@needs_node
def test_headline_counts_the_models_and_gives_each_family_its_range():
    one = _input(bases={"ocf": 5000.0, "fcf": None, "nfcf": None, "ni": None})
    one["history"] = {"multiples": None}
    no_price = dict(_input(), price=None)
    charts = _build({"company": _input(), "one": one, "no_price": no_price})

    company = charts["company"]
    assert company["summary"]["count"] == 6            # four cash flow bases, P/E and P/S
    assert "is below 5 of 6 models" in company["words"]
    assert "· cash flow $141 to $205 · market history $88.00 to $120" in company["words"]
    assert "is below the one model · cash flow $205" in charts["one"]["words"]
    assert charts["no_price"]["price"] is None
    assert "6 models · cash flow" in charts["no_price"]["words"] and "Price $" not in charts["no_price"]["words"]


@needs_node
def test_a_value_far_above_the_price_is_cut_off_at_the_axis():
    big = _input(bases={"ocf": 50000.0, "fcf": 4000.0, "nfcf": 4200.0, "ni": 3500.0})
    charts = _build({"big": big, "usual": _input()})
    chart = charts["big"]
    # The axis ends at three times the price, the multiple the screener flags a value beyond
    assert chart["axisMax"] == pytest.approx(300 * 1.04)
    assert chart["at"] == pytest.approx(100 / (300 * 1.04))
    assert _rows(chart)["ocf"]["value"] > 1000
    assert chart["html"].count("range-bar clipped") == 1       # the notched end says the bar carries on
    assert "range-bar clipped" not in charts["usual"]["html"]


# ── The chart's markup ──────────────────────────────────────────────────────

@needs_node
def test_rows_are_buttons_only_where_a_page_lets_them_be_chosen():
    charts = _build({"read_only": _input(), "choose": _input(switchable=True)})

    read_only = charts["read_only"]["html"]
    assert "<button" not in read_only and "data-switch" not in read_only
    assert read_only.count('tabindex="0"') == 7          # every row can still take keyboard focus for its tooltip

    choose = charts["choose"]["html"]
    assert re.findall(r'data-switch="(\w+)"', choose) == ["fcf", "nfcf", "ni"]     # not the active one
    assert [row["switchable"] for row in charts["choose"]["rows"]] == [False, True, True, True, False, False, False]


@needs_node
def test_a_page_can_replace_the_words_but_not_the_markup():
    out = _node(DRAW + """
const model = MC.build(input);
console.log(JSON.stringify({
  usual: MC.render(model),
  other: MC.render(model, { flag: 'BASIS', flagWord: 'screener’s basis', dcfHint: 'Growth <b>10%</b>', dcfNote: 'A & B' }),
}));""", _input())
    assert '<span class="range-flag">ACTIVE</span>' in out["usual"] and "(active)" in out["usual"]
    assert "Click a row to switch to it." in out["usual"]
    assert '<span class="range-flag">BASIS</span>' in out["other"] and "(screener’s basis)" in out["other"]
    assert "Growth &lt;b&gt;10%&lt;/b&gt;" in out["other"] and "A &amp; B" in out["other"]   # a page's words are text, not markup
    assert "Click a row" not in out["other"]
    # Same elements and classes in the same order: only the words differ, plus the one note a page may add
    shape = lambda html: [(tag, cls) for tag, cls in re.findall(r"<(\w+)(?:[^>]*?\bclass=\"([^\"]*)\")?", html)]
    usual, other = shape(out["usual"]), shape(out["other"])
    added = other.index(("p", "range-note"))
    assert other[:added] + other[added + 1:] == usual


@needs_node
def test_stylesheet_has_a_rule_for_every_class_the_chart_uses():
    big = _input(bases={"ocf": 50000.0, "fcf": -5.0, "nfcf": 4200.0, "ni": 3500.0}, switchable=True)
    html = _build({"chart": big})["chart"]["html"]
    used = {name for classes in re.findall(r'class="([^"]*)"', html) for name in classes.split()}
    css = STYLES.read_text(encoding="utf-8")
    styled = set(re.findall(r"\.([a-z][\w-]*)", css))
    # `table-wrap` and the gap colours are styled through their parents
    missing = {name for name in used if name not in styled}
    assert not missing, f"no rule in model-comparison.css for: {sorted(missing)}"
    assert {"range-card", "range-row", "range-bar", "range-flag", "clipped", "none", "active"} <= used


# ── A snapshot record, under the screener's rules ───────────────────────────

@needs_node
def test_an_ordinary_company_is_drawn_at_the_screeners_rates():
    stock = _record(growth_1_5_pct=40.0, growth_applied_pct=25.0, growth_capped=True, current_price=300.0)
    assert stock["rating"] == "rated" and stock["basis"] == "cash_flow"
    chart = _from_snapshot({"stock": stock})["stock"]
    rows = _rows(chart)

    # The row the screener's value comes from shows the snapshot's own figure, to the cent
    assert [key for key in ROW_ORDER if rows[key]["active"]] == ["ocf"]
    assert rows["ocf"]["value"] == stock["intrinsic_value"]
    assert rows["ocf"]["figure"] == f"${stock['intrinsic_value']:,.2f}"
    # Every other base is run at the same rates: the capped growth, half of it, then 4%
    for key, cash_flow in (("fcf", 4000.0), ("nfcf", 4200.0), ("ni", 3500.0)):
        assert rows[key]["value"] == pytest.approx(_python_dcf(cash_flow, growth=25.0), abs=CENT)
        assert rows[key]["lines"][1] == "growing 25.00%, 12.50%, then 4.00% a year"
    assert chart["hint"] == "Growth 25.00% (capped), 12.50%, then 4.00% a year; discounted at 6.26%."
    assert rows["pe"]["value"] == 120.0 and rows["ps"]["value"] == 88.0

    assert '<span class="range-flag">BASIS</span>' in chart["html"]
    assert "<button" not in chart["html"]              # nothing to switch: the page has no inputs
    assert "Years 6–10 at half of that" in chart["words"]


@needs_node
def test_a_financial_company_is_drawn_on_net_income_alone():
    bank = _record(sector="Financial Services", industry="Banks - Diversified",
                   ocf_m=-20000.0, fcf_m=-21000.0, normalized_fcf_m=None, debt_m=400000.0, cash_m=300000.0)
    assert (bank["basis"], bank["method"], bank["rating"]) == ("earnings", "ni", "rated")
    chart = _from_snapshot({"bank": bank})["bank"]
    rows = _rows(chart)

    assert [key for key in ROW_ORDER if rows[key]["active"]] == ["ni"]
    assert rows["ni"]["value"] == bank["intrinsic_value"]
    assert rows["ni"]["lines"][2] == "discounted at 6.26%, with no debt or cash adjustment"
    # Its cash flow and debt are not what they are for an ordinary company, so the other bases are not run
    for key in ("ocf", "fcf", "nfcf"):
        assert rows[key]["value"] is None and rows[key]["how"] == "not used for financial companies"
    # What the market has paid for its earnings and book value needs none of that
    assert rows["pe"]["value"] == 120.0
    assert "A financial company is valued on net income" in chart["words"]


@needs_node
def test_a_reit_gets_no_cash_flow_rows_and_no_earnings_multiple():
    book = dict(MULTIPLES["pb"], by_period=[None, 3.0, 3.5, 4.0], typical=3.5, years_used=3, value=105.0, reason=None)
    reit = _record(sector="Real Estate", industry="REIT - Industrial", multiples=dict(MULTIPLES, pb=book))
    assert (reit["basis"], reit["rating"], reit["rating_reason"]) == ("not_rated", "not_rated", "reit")
    chart = _from_snapshot({"reit": reit})["reit"]
    rows = _rows(chart)

    assert {rows[key]["how"] for key in BASES} == {"not used for REITs"}
    assert not any(rows[key]["value"] or rows[key]["active"] for key in BASES)
    assert "range-flag" not in chart["html"]           # no intrinsic value, so no row is its basis
    assert chart["hint"] == "Not run for a REIT, which is judged on funds from operations."
    assert "Years 6–10" not in chart["words"]          # no note about a model that was not run

    # Reported earnings are the measure the screener refuses for a REIT, so a multiple of them goes too,
    # though the snapshot has one
    assert reit["multiples"]["pe"]["value"] == 120.0
    assert rows["pe"]["value"] is None
    assert rows["pe"]["how"] == "not used for REITs: depreciation distorts their earnings"
    assert "<td>P/E</td>" not in chart["html"] and "<td>P/S</td>" in chart["html"]   # nor its years in the table
    # Sales and book value use neither cash flow nor earnings, so they are still drawn
    assert (rows["ps"]["value"], rows["pb"]["value"]) == (88.0, 105.0)
    assert chart["summary"]["count"] == 2
    assert "is below 1 of 2 models · market history $88.00 to $105 " in chart["words"]   # no cash flow range in the headline

    # The calculator leaves the choice to its visitor: the same multiples there draw all three
    assert _rows(_build({"page": dict(_input(), history={"multiples": reit["multiples"]})})["page"])["pe"]["value"] == 120.0


@needs_node
def test_a_low_confidence_value_is_drawn_like_any_other():
    far_above = _record(current_price=20.0)
    negative = _record(debt_m=200000.0)
    far_below = _record(current_price=900.0)
    assert [s["rating_reason"] for s in (far_above, negative, far_below)] == [
        "above_price_multiple", "negative_value", "below_price_multiple"]
    charts = _from_snapshot({"above": far_above, "negative": negative, "below": far_below})

    # More than 3× the price: the bar is cut off at the axis, the figure is still the screener's
    above = charts["above"]
    assert _rows(above)["ocf"]["value"] == far_above["intrinsic_value"]
    assert above["axisMax"] == pytest.approx(3 * 20.0 * 1.04)
    assert "range-bar clipped" in above["html"]

    # Negative: the basis row has no bar and says why, and the screener's negative figure is not drawn as a value
    rows = _rows(charts["negative"])
    assert negative["intrinsic_value"] < 0
    assert rows["ocf"]["active"] and rows["ocf"]["value"] is None
    assert rows["ocf"]["how"] == "from $5.00B a year: below zero after debt"
    assert rows["pe"]["value"] == 120.0                # the other family still gives a view

    # Under a third of the price: drawn as it is, far to the left of the price line
    below = charts["below"]
    assert _rows(below)["ocf"]["value"] == far_below["intrinsic_value"]
    assert "is above all 6 models" in below["words"]


@needs_node
def test_a_profitable_company_on_a_negative_base_is_not_valued_on_it():
    # Operating cash flow over 1.5 times net income selects free cash flow, and that is negative (a utility
    # building out its network). The screener gives no value and does not move to another base.
    utility = _record(method="fcf", ocf_m=5000.0, fcf_m=-812.0, normalized_fcf_m=-300.0, ni_ttm_m=2500.0)
    # Net cash would have turned twenty years of outflows into a positive figure (EchoStar, December 2026)
    cash_rich = _record(ocf_m=-80.0, fcf_m=-500.0, normalized_fcf_m=-300.0, ni_ttm_m=9000.0,
                        debt_m=1000.0, cash_m=30000.0, growth_1_5_pct=-50.0, growth_applied_pct=-50.0)
    for stock in (utility, cash_rich):
        assert (stock["rating"], stock["rating_reason"], stock["intrinsic_value"]) == (
            "not_rated", "negative_cash_flow", None)
    charts = _from_snapshot({"utility": utility, "cash_rich": cash_rich})

    # The basis row is still the base the screener selects, and says why it has no value
    rows = _rows(charts["utility"])
    assert rows["fcf"]["active"] and rows["fcf"]["value"] is None
    assert rows["fcf"]["how"] == "negative (−$812M), so a DCF does not apply"
    assert rows["nfcf"]["how"] == "negative (−$300M), so a DCF does not apply"
    # The other bases are drawn as what they are, so the visitor sees what each would give
    assert rows["ocf"]["value"] == pytest.approx(_python_dcf(5000.0), abs=CENT) and not rows["ocf"]["active"]
    assert rows["ni"]["value"] == pytest.approx(_python_dcf(2500.0), abs=CENT)
    assert rows["pe"]["value"] == 120.0
    # The note does not point at an intrinsic value the page does not have
    assert "the one the screener selects. It cannot be discounted here" in charts["utility"]["words"]
    assert "behind the intrinsic value above" not in charts["utility"]["words"]

    # Net cash does not rescue a negative base: no row keeps a figure the screener no longer reports
    rows = _rows(charts["cash_rich"])
    assert rows["ocf"]["active"] and rows["ocf"]["value"] is None
    assert rows["ocf"]["how"] == "negative (−$80M), so a DCF does not apply"
    assert rows["fcf"]["how"] == "negative (−$500M), so a DCF does not apply"
    # A shrinking cash flow is written with a minus sign, like every other negative figure on the page
    assert rows["ni"]["lines"][1] == "growing −50.00%, −25.00%, then 4.00% a year"
    assert charts["cash_rich"]["hint"] == "Growth −50.00%, −25.00%, then 4.00% a year; discounted at 6.26%."

    # The calculator refuses it the same way, whatever figure its own inputs produced
    page_input = _input(bases={"ocf": -80.0, "fcf": 4000.0, "nfcf": 4200.0, "ni": 3500.0},
                        activeCashFlow=-80.0, activeValue=57.0)
    assert _rows(_build({"page": page_input})["page"])["ocf"]["how"] == "negative (−$80M), so a DCF does not apply"

    # An ordinary stock's note still points at its intrinsic value
    assert "behind the intrinsic value above" in _from_snapshot({"s": _record()})["s"]["words"]


@needs_node
def test_a_loss_maker_keeps_the_bases_that_can_be_discounted():
    loss = _record(method="fcf", ni_ttm_m=-900.0, fcf_m=-300.0, normalized_fcf_m=-150.0)
    assert (loss["rating"], loss["rating_reason"], loss["intrinsic_value"]) == ("not_rated", "negative_earnings", None)
    rows = _rows(_from_snapshot({"loss": loss})["loss"])

    # The screener's basis is free cash flow, and that row says why there is no intrinsic value
    assert rows["fcf"]["active"] and rows["fcf"]["value"] is None
    assert rows["fcf"]["how"] == "negative (−$300M), so a DCF does not apply"
    assert rows["ni"]["how"] == "negative (−$900M), so a DCF does not apply"
    assert rows["nfcf"]["value"] is None
    # Operating cash flow is positive, so that base can still be discounted and is labelled as what it is
    assert rows["ocf"]["value"] == pytest.approx(_python_dcf(5000.0), abs=CENT) and not rows["ocf"]["active"]


@needs_node
def test_a_record_from_before_the_new_fields_says_so():
    old = _record()
    del old["multiples"], old["normalized_fcf_m"]
    blank = _record(normalized_fcf_m=None, multiples={"available": False, "reason": "history"})
    charts = _from_snapshot({"old": old, "blank": blank})

    rows = _rows(charts["old"])
    assert [rows[key]["how"] for key in ("nfcf", "pe", "ps", "pb")] == [NOT_YET] * 4
    assert rows["ocf"]["value"] == old["intrinsic_value"]        # the first family needs nothing new
    assert charts["old"]["summary"]["count"] == 3

    # Once the nightly job has written the fields, an empty one is a fact about the company
    rows = _rows(charts["blank"])
    assert rows["nfcf"]["how"] == "no figure available"
    assert rows["pe"]["how"] == "not enough price or statement history"


@needs_node
def test_a_record_with_nothing_in_it_draws_nothing():
    from scripts.fetch_sp500 import empty_record
    no_rates = _record(growth_applied_pct=None, multiples=None)
    charts = _from_snapshot({"empty": empty_record("TEST"), "no_rates": no_rates})
    assert charts["empty"] is None and charts["no_rates"] is None


# ── Every record in the snapshot ────────────────────────────────────────────

@needs_node
def test_every_snapshot_record_draws_cleanly_and_agrees_with_the_python_dcf():
    snapshot = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    stocks = {s["ticker"]: s for s in snapshot["stocks"]}
    assert len(stocks) > 400, "the snapshot is missing most of the index"
    charts = _from_snapshot(stocks, snapshot.get("model"))
    max_multiple = snapshot["model"]["plausible_max_price_multiple"]

    drawn = 0
    for ticker, stock in stocks.items():
        chart = charts[ticker]
        value = stock.get("intrinsic_value")
        if chart is None:
            assert value is None or value <= 0, f"{ticker}: a stock with an intrinsic value got no chart"
            continue
        drawn += 1
        rows = _rows(chart)
        assert [row["key"] for row in chart["rows"]] == ROW_ORDER, ticker
        for row in chart["rows"]:
            assert isinstance(row["how"], str) and row["how"], (ticker, row["key"])
            assert row["value"] is None or row["value"] > 0, (ticker, row["key"])
        assert not re.search(r"\b(NaN|undefined|Infinity|null)\b", chart["words"]), ticker

        # The basis row is the screener's own figure
        active = [key for key in ROW_ORDER if rows[key]["active"]]
        if stock["basis"] == "not_rated":
            assert active == [] and {rows[key]["how"] for key in BASES} == {"not used for REITs"}, ticker
        else:
            assert active == [stock["method"]], ticker
            # No row has a value on a negative base. A record written before the screener stopped
            # valuing one (December 2026) may still carry a figure; the row does not draw it.
            figure = stock["ni_ttm_m"] if stock["method"] == "ni" else stock[stock["method"] + "_m"]
            usable = value is not None and value > 0 and not (figure is not None and figure < 0)
            assert rows[stock["method"]]["value"] == (value if usable else None), ticker

            # Every other cash flow row is what the Python DCF gives for that base
            financial = stock["basis"] == "earnings"
            figures = {"ocf": stock["ocf_m"], "fcf": stock["fcf_m"],
                       "nfcf": stock.get("normalized_fcf_m"), "ni": stock["ni_ttm_m"]}
            for key in BASES:
                if key == stock["method"]:
                    continue
                cash_flow = figures[key]
                if (financial and key != "ni") or cash_flow is None or cash_flow < 0:
                    assert rows[key]["value"] is None, (ticker, key)
                    continue
                expected, _ = calculate_intrinsic_value(
                    cash_flow, stock["growth_applied_pct"], stock["discount_rate_pct"],
                    stock["shares_outstanding_m"],
                    0 if financial else stock["debt_m"], 0 if financial else stock["cash_m"])
                if expected > 0:
                    assert rows[key]["value"] == pytest.approx(expected, abs=CENT), (ticker, key)
                else:
                    assert rows[key]["value"] is None, (ticker, key)

        # The market-history rows are the snapshot's own figures, or say why there are none
        multiples = stock.get("multiples")
        for key in ("pe", "ps", "pb"):
            if "multiples" not in stock:
                assert rows[key]["how"] == NOT_YET, (ticker, key)
            elif multiples and multiples.get("available"):
                if key == "pe" and stock["basis"] == "not_rated":
                    assert rows[key]["value"] is None and rows[key]["how"].startswith("not used for REITs"), ticker
                else:
                    assert rows[key]["value"] == multiples[key]["value"], (ticker, key)
            else:
                assert rows[key]["value"] is None, (ticker, key)
        if "normalized_fcf_m" not in stock and stock["basis"] == "cash_flow":
            assert rows["nfcf"]["how"] == NOT_YET, ticker

        # The price line sits inside the chart, and no bar runs past three times the price
        price = stock["current_price"]
        assert 0 < chart["at"] <= 1, ticker
        assert chart["axisMax"] <= price * max_multiple * 1.04 + 1e-9, ticker
        assert chart["axisMax"] >= price * 1.1 * 1.04 - 1e-9, ticker

    valued = sum(1 for s in stocks.values() if s.get("intrinsic_value") is not None and s["intrinsic_value"] > 0)
    assert drawn >= valued > 400


# ── The calculator's side ───────────────────────────────────────────────────

def _calculator_chart(cases):
    """Run the calculator page's own `buildValuationRange` under Node: {name: {html, rows}}."""
    html = CALCULATOR.read_text(encoding="utf-8").replace("\r\n", "\n")
    match = re.search(r"function buildValuationRange\(.*?\n}\n", html, re.S)
    assert match, "buildValuationRange not found in the calculator page"
    script = (
        f"const ModelComparison = require({json.dumps(str(MODULE))});\n"
        "let lastData = null, calcCache = null, rangeModels = [];\n"
        + match.group(0) +
        "const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
        "const out = {};\n"
        "for (const name of Object.keys(input)) {\n"
        "  lastData = input[name].d; rangeModels = [];\n"
        "  const html = buildValuationRange(input[name].a);\n"
        "  out[name] = { html, rows: rangeModels.map(r => ({ key: r.key, how: r.how, value: r.value,\n"
        "    active: r.active === true, switchable: r.switchable === true })) };\n"
        "}\n"
        "console.log(JSON.stringify(out));\n"
    )
    done = subprocess.run(["node", "-e", script], input=json.dumps(cases), capture_output=True,
                          text=True, encoding="utf-8", check=True)
    return json.loads(done.stdout)


def _calculator_case(data=None, **inputs):
    d = {"basis": "cash_flow", "ocf_millions": 5000.0, "fcf_millions": 4000.0,
         "normalized_fcf_millions": 4200.0, "ni_millions": 3500.0, "multiples": MULTIPLES,
         "model": {"plausible_max_price_multiple": 3}}
    d.update(data or {})
    a = {"g1": 0.10, "g2": 0.05, "g3": 0.04, "r": 0.0626, "debt": 6000.0, "cash": 2000.0, "shares": 500.0,
         "exchangeRate": 1, "sym": "$", "lastClose": 100.0, "method": "fcf", "CF": 4000.0,
         "ivFinal": _python_dcf(4000.0)}
    a.update(inputs)
    return {"d": d, "a": a}


@needs_node
def test_calculator_draws_the_chart_from_its_inputs_and_keeps_its_own_words():
    charts = _calculator_chart({
        "live": _calculator_case(),
        "cached": _calculator_case({"_from_cache": True, "multiples": None, "normalized_fcf_millions": None}),
        "unconfirmed": _calculator_case({"currency_unverified": True}),
        "converted": _calculator_case(exchangeRate=0.03, sym="NT$"),
        "currencies": _calculator_case({"multiples": {"available": False, "reason": "currency"}}),
        "bank": _calculator_case({"basis": "earnings"}, method="ni", CF=3500.0, debt=0, cash=0,
                                 ivFinal=_python_dcf(3500.0, debt=0, cash=0)),
    })
    by_key = lambda name: {row["key"]: row for row in charts[name]["rows"]}

    live = by_key("live")
    assert [key for key in ROW_ORDER if live[key]["active"]] == ["fcf"]       # the base the visitor chose
    assert live["fcf"]["value"] == _python_dcf(4000.0)                        # the page's own result, not a second run
    assert live["ocf"]["value"] == pytest.approx(_python_dcf(5000.0), abs=CENT)
    assert [key for key in ROW_ORDER if live[key]["switchable"]] == ["ocf", "nfcf", "ni"]
    html = charts["live"]["html"]
    assert '<span class="range-flag">ACTIVE</span>' in html
    assert "At the growth and discount rates entered. Click a row to switch to it." in html
    assert "These three values do not move with the growth and discount rates." in html
    assert 'class="range-card result-section"' in html                        # the page's own card class

    # The page's own reasons, which the stock page never has
    cached = by_key("cached")
    assert [cached[key]["how"] for key in ("nfcf", "pe", "ps", "pb")] == ["needs live data"] * 4
    assert {by_key("unconfirmed")[key]["how"] for key in ("pe", "ps", "pb")} == {"reporting currency unconfirmed"}
    assert {by_key("converted")[key]["how"] for key in ("pe", "ps", "pb")} == {"not available while an exchange rate is applied"}
    assert {by_key("currencies")[key]["how"] for key in ("pe", "ps", "pb")} == {
        "statements and share price are in different currencies"}
    assert {by_key("bank")[key]["how"] for key in ("ocf", "fcf", "nfcf")} == {"not used for banks and insurers"}


# ── Both pages load the one module ──────────────────────────────────────────

def test_both_pages_load_the_module_and_keep_no_copy_of_it():
    module_tag = '<script src="../../shared/model-comparison.js"></script>'
    for page, first_use in ((CALCULATOR, "ModelComparison.build("), (STOCK_PAGE, "ModelComparison.build(")):
        html = page.read_text(encoding="utf-8")
        assert html.index(module_tag) < html.index(first_use), f"{page.name} uses the module before loading it"
        # The shared stylesheet comes before the page's own styles, so the page can adjust the card
        assert html.index("shared/model-comparison.css") < html.index("<style>"), page.name
        assert "function computeIV(" not in html and "function rangeAxisMax(" not in html, page.name
        assert ".range-row {" not in html and ".range-row{" not in html, f"{page.name} restyles the chart's rows"


def test_stock_page_draws_the_chart_from_the_snapshot_alone():
    html = STOCK_PAGE.read_text(encoding="utf-8")
    assert 'id="model-comparison"' in html
    assert "ModelComparison.fromSnapshot(stock, modelRules)" in html
    assert "ModelComparison.snapshotText(stock)" in html and "ModelComparison.wireTooltip(" in html
    assert html.index("renderModelComparison(stock);") > html.index("function populatePage(")
    # The page stays static: its data is the two snapshots, never the calculator's live server
    fetched = re.findall(r"fetch\(\s*'([^']+)'", html)
    assert fetched == ["data.json", "../moat/data.json"], fetched
    assert "fetch-stock" not in html and "onrender.com" not in html


def test_module_runs_without_a_page():
    """Everything but the tooltip is a pure function: no `document` or `window` outside `wireTooltip`."""
    source = MODULE.read_text(encoding="utf-8")
    before_tooltip = source[:source.index("function wireTooltip(")]
    code = re.sub(r"/\*.*?\*/|//[^\n]*", "", before_tooltip, flags=re.S)
    assert not re.search(r"\b(document|window)\b", code)
