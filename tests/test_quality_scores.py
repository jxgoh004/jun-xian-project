"""Quality scores on the screener's stock page and table (docs/projects/screener/quality.js).

Six pillars, each scored 0-10 from named parts. Covers the banding and roll-up
rules, the cases where a score must be withheld rather than invented (losses,
the financial sector, thin history), agreement with the moat analyzer's return
on invested capital, that every record in the S&P 500 snapshot scores cleanly,
and the screener table's sorting and filtering on the scores. The JavaScript
runs under Node; nothing here touches the network.
"""
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
QUALITY = ROOT / "docs" / "projects" / "screener" / "quality.js"
STOCK_PAGE = ROOT / "docs" / "projects" / "screener" / "stock.html"
SCREENER = ROOT / "docs" / "projects" / "screener" / "index.html"
SNAPSHOT = ROOT / "docs" / "projects" / "screener" / "data.json"

sys.path.insert(0, str(ROOT / "economic-moat"))
import moat_scoring  # noqa: E402

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")

# A score is rounded to one decimal in JavaScript; allow for the last digit.
ROUNDING = 0.051


def _node(body, payload=None):
    """Run `body` under Node with `Quality` loaded and `input` holding the payload; return what it prints, parsed."""
    script = (
        f"const Quality = require({json.dumps(str(QUALITY))});\n"
        "const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
        f"{body}\n"
    )
    done = subprocess.run(["node", "-e", script], input=json.dumps(payload), capture_output=True,
                          text=True, encoding="utf-8", check=True)
    return json.loads(done.stdout)


def _score_all(stocks):
    """Score several records in one Node process: {name: {pillar key: pillar}}."""
    return _node(
        "const out = {};\n"
        "for (const name of Object.keys(input)) {\n"
        "  out[name] = {};\n"
        "  for (const p of Quality.score(input[name]).pillars) out[name][p.key] = p;\n"
        "}\n"
        "console.log(JSON.stringify(out));",
        stocks,
    )


def _parts(pillar):
    return {part["label"]: part for part in pillar["parts"]}


def _banded(rules, name, value):
    """What a band should give: a straight line from 0 at `zero` to 10 at `full`, held at both ends."""
    band = rules["bands"][name]
    share = (value - band["zero"]) / (band["full"] - band["zero"])
    return pytest.approx(round(max(0.0, min(1.0, share)) * 10, 1), abs=ROUNDING)


def _grow(start, rates):
    """A line that starts at `start` and then grows by each rate (in %) in turn."""
    values = [float(start)]
    for rate in rates:
        values.append(values[-1] * (1 + rate / 100))
    return values


def _trends(**lines):
    """Four fiscal years growing 5% a year on every line, then a trailing-twelve-months column."""
    trends = {
        "years": [2022, 2023, 2024, 2025, "TTM"],
        "revenue":             _grow(8000, [5, 5, 5]) + [10000.0],
        "operating_income":    _grow(1600, [5, 5, 5]) + [2000.0],
        "operating_cash_flow": _grow(1800, [5, 5, 5]) + [2000.0],
        "net_income":          _grow(1000, [5, 5, 5]) + [1200.0],
        "free_cash_flow":      _grow(1200, [5, 5, 5]) + [1500.0],
    }
    trends.update(lines)
    return trends


def _stock(**changes):
    """A steady, profitable, lightly indebted company. Each test changes the one thing it is about."""
    stock = {
        "ticker": "TEST", "sector": "Technology", "basis": "cash_flow",
        "book_value_per_share": 50.0, "shares_outstanding_m": 100.0,        # equity 5,000
        "debt_m": 2000.0, "cash_m": 1000.0, "ocf_m": 2000.0,
        "return_on_equity": 0.20, "revenue_ttm_m": 10000.0, "fcf_m": 1500.0, "ni_ttm_m": 1200.0,
        "growth_1_5_pct": 10.0, "moat": "Narrow", "moat_score": 6.0,
        "rating": "rated", "discount_pct": 10.0, "valuation_label": "Undervalued", "intrinsic_value": 110.0,
        "trends": _trends(),
    }
    stock.update(changes)
    return stock


@pytest.fixture(scope="module")
def rules():
    return _node("console.log(JSON.stringify(Quality.RULES));")


# ── Bands, ranks and the roll-up ─────────────────────────────────────────────

@needs_node
def test_every_band_is_a_straight_line_between_its_two_ends(rules):
    probes = {}
    for name, band in rules["bands"].items():
        zero, step = band["zero"], band["full"] - band["zero"]
        probes[name] = [zero - step, zero, zero + step / 4, zero + step / 2, zero + step, zero + 2 * step]
    out = _node(
        "const out = {};\n"
        "for (const name of Object.keys(input)) out[name] = input[name].map(v => Quality.band(v, name));\n"
        "out.missing = [Quality.band(null, 'roic_pct'), Quality.band(NaN, 'roic_pct'), Quality.band('12', 'roic_pct')];\n"
        "console.log(JSON.stringify(out));",
        probes,
    )
    for name in rules["bands"]:
        assert out[name] == [0, 0, 2.5, 5, 10, 10], name
    # Nothing to measure is no score, never a zero
    assert out["missing"] == [None, None, None]


@needs_node
def test_rank_thresholds(rules):
    high, medium = rules["rank"]["high"], rules["rank"]["medium"]
    out = _node("console.log(JSON.stringify(input.map(v => Quality.rank(v))));",
                [10, high, high - 0.1, medium, medium - 0.1, 0, None])
    assert out == ["High", "High", "Medium", "Medium", "Low", "Low", None]


@needs_node
def test_a_pillar_is_the_plain_average_of_the_parts_that_could_be_scored():
    scored = _score_all({
        "whole": _stock(),
        "no_estimate": _stock(growth_1_5_pct=None),
        "nothing": _stock(growth_1_5_pct=None, trends=_trends(revenue=[None, None, None, 9000.0, 10000.0])),
    })
    for name, pillars in scored.items():
        for key, pillar in pillars.items():
            if not pillar["parts"]:      # the moat pillar has no parts: its score is the moat analysis's
                continue
            scores = [part["score"] for part in pillar["parts"] if part["score"] is not None]
            if scores:
                assert pillar["score"] == pytest.approx(sum(scores) / len(scores), abs=ROUNDING), (name, key)
            else:
                assert pillar["score"] is None, (name, key)

    growth = scored["no_estimate"]["growth"]
    assert _parts(growth)["Expected earnings growth"]["score"] is None       # missing, not zero
    assert growth["score"] == _parts(growth)["Revenue growth, last 3 years"]["score"]
    # With nothing to go on there is no score and no rank
    assert scored["nothing"]["growth"]["score"] is None and scored["nothing"]["growth"]["rank"] is None


# ── Predictability ───────────────────────────────────────────────────────────

@needs_node
def test_predictability_reads_the_gap_between_the_best_and_worst_year(rules):
    scored = _score_all({
        "steady": _stock(),
        "uneven": _stock(trends=_trends(revenue=_grow(8000, [10, 4, 10]) + [10000.0])),
    })
    steady = scored["steady"]["predictability"]
    assert [part["score"] for part in steady["parts"]] == [10, 10, 10] and steady["rank"] == "High"
    assert _parts(steady)["Revenue growth"]["text"] == "between +5.0% and +5.0% a year"

    uneven = _parts(scored["uneven"]["predictability"])["Revenue growth"]
    assert uneven["text"] == "between +4.0% and +10.0% a year"
    assert uneven["score"] == _banded(rules, "revenue_growth_spread_pp", 6.0)


@needs_node
def test_thin_and_fat_margins_are_judged_alike():
    """A grocer and a software company whose profits took the same path are equally predictable.

    Measured in margin points the grocer would look far steadier, only because
    its whole margin is a few points wide.
    """
    path = [12, -8, 15]                                  # the same three years of profit growth
    scored = _score_all({
        "grocer":   _stock(trends=_trends(operating_income=_grow(240, path) + [300.0])),     # about 3% of revenue
        "software": _stock(trends=_trends(operating_income=_grow(3200, path) + [4000.0])),   # about 40%
    })
    grocer = _parts(scored["grocer"]["predictability"])["Operating income growth"]
    software = _parts(scored["software"]["predictability"])["Operating income growth"]
    assert grocer["score"] == software["score"] and grocer["text"] == software["text"]
    assert grocer["text"] == "between −8.0% and +15.0% a year"
    assert 0 < grocer["score"] < 10


@needs_node
def test_a_loss_year_scores_zero_for_predictability():
    scored = _score_all({
        "loss":     _stock(trends=_trends(operating_income=[1600.0, -200.0, 1700.0, 1800.0, 2000.0])),
        "burn":     _stock(trends=_trends(operating_cash_flow=[1800.0, -50.0, -10.0, 1900.0, 2000.0])),
        "ttm_only": _stock(trends=_trends(operating_income=_grow(1600, [5, 5, 5]) + [-900.0])),
    })
    loss = _parts(scored["loss"]["predictability"])["Operating income growth"]
    assert (loss["score"], loss["text"]) == (0, "a loss in 1 of 4 years")
    burn = _parts(scored["burn"]["predictability"])["Operating cash flow growth"]
    assert (burn["score"], burn["text"]) == (0, "negative in 2 of 4 years")
    # Only whole fiscal years count: a bad trailing twelve months is not one of them
    assert _parts(scored["ttm_only"]["predictability"])["Operating income growth"]["score"] == 10


@needs_node
def test_thin_history_is_not_scored():
    scored = _score_all({
        "two_years": _stock(trends={
            "years": [2024, 2025, "TTM"],
            "revenue":             [9000.0, 9500.0, 10000.0],
            "operating_income":    [1800.0, 1900.0, 2000.0],
            "operating_cash_flow": [1900.0, 2000.0, 2000.0],
            "net_income":          [1100.0, 1150.0, 1200.0],
            "free_cash_flow":      [1300.0, 1400.0, 1500.0],
        }),
        "gap": _stock(trends=_trends(operating_income=[1600.0, None, None, 1800.0, 2000.0])),
        "no_trends": _stock(trends=None),
    })
    two = scored["two_years"]
    assert two["predictability"]["score"] is None and two["predictability"]["rank"] is None
    assert all(part["text"] == "not enough fiscal years on record" for part in two["predictability"]["parts"])
    assert _parts(two["strength"])["Free cash flow"]["score"] is None
    # One line with gaps does not sink the pillar: the others still carry it
    gap = scored["gap"]["predictability"]
    assert _parts(gap)["Operating income growth"]["score"] is None and gap["score"] == 10
    # A record with no history at all still comes back as six pillars
    assert len(scored["no_trends"]) == 6 and scored["no_trends"]["predictability"]["score"] is None


# ── Profitability ────────────────────────────────────────────────────────────

@needs_node
def test_return_on_invested_capital_leaves_cash_out_but_only_up_to_half(rules):
    after_tax = 1 - rules["tax_rate"]
    latest = _grow(1600, [5, 5, 5])[-1]                  # the latest fiscal year, not the trailing twelve months
    out = _node("console.log(JSON.stringify(input.map(s => Quality.roicPct(s))));", [
        _stock(),                                         # equity 5,000 + debt 2,000 - cash 1,000
        _stock(cash_m=6000.0),                            # cash may take out at most half of the 7,000
        _stock(book_value_per_share=None),
        _stock(book_value_per_share=-80.0),               # equity -8,000: nothing invested to earn a return on
    ])
    assert out[0] == pytest.approx(100 * latest * after_tax / 6000)
    assert out[1] == pytest.approx(100 * latest * after_tax / (rules["min_invested_share"] * 7000))
    assert out[2] is None and out[3] is None


@needs_node
def test_return_on_invested_capital_matches_the_moat_analyzer():
    """One definition across the site: the stock page and the moat analysis must not disagree about a company."""
    stocks = json.loads(SNAPSHOT.read_text(encoding="utf-8"))["stocks"]
    ours = _node("console.log(JSON.stringify(require(input).stocks.map(s => Quality.roicPct(s))));", str(SNAPSHOT))
    assert len(ours) == len(stocks)
    compared = 0
    for stock, js in zip(stocks, ours):
        theirs = moat_scoring.build_fact_sheet(stock)["roic_approx_pct"]      # rounded to one decimal
        if theirs is None:
            assert js is None, stock["ticker"]
        else:
            assert js == pytest.approx(theirs, abs=ROUNDING), stock["ticker"]
            compared += 1
    assert compared > 400


@needs_node
def test_return_on_equity_is_withheld_when_equity_is_negative():
    scored = _score_all({
        "buybacks":  _stock(book_value_per_share=-5.0, return_on_equity=3.2),     # Yahoo still reports a figure
        "no_figure": _stock(return_on_equity=None),
    })
    part = _parts(scored["buybacks"]["profitability"])["Return on equity"]
    assert part["score"] is None and part["text"] == "not meaningful: equity is negative"
    assert _parts(scored["no_figure"]["profitability"])["Return on equity"]["text"] == "not available"
    # The pillar then rests on the three parts that remain
    assert scored["buybacks"]["profitability"]["score"] is not None


@needs_node
def test_margins_are_the_latest_twelve_months(rules):
    stock = _stock(trends=_trends(operating_income=_grow(1600, [5, 5, 5]) + [2500.0]))
    parts = _parts(_score_all({"s": stock})["s"]["profitability"])
    assert parts["Operating margin"]["text"] == "25.0%"              # 2,500 of 10,000: the TTM column, not 20%
    assert parts["Operating margin"]["score"] == _banded(rules, "operating_margin_pct", 25.0)
    assert parts["Free cash flow margin"]["text"] == "15.0%"         # 1,500 of 10,000
    assert parts["Return on equity"]["text"] == "20.0%"


# ── The financial sector ─────────────────────────────────────────────────────

@needs_node
def test_the_financial_sector_is_scored_on_net_income_and_not_on_debt():
    scored = _score_all({
        "bank":      _stock(sector="Financial Services", basis="earnings"),
        "by_sector": _stock(sector="Financial Services", basis="not_rated"),
    })
    for name in ("bank", "by_sector"):
        bank = scored[name]
        assert [part["label"] for part in bank["predictability"]["parts"]] == ["Revenue growth", "Net income growth"]
        assert [part["label"] for part in bank["profitability"]["parts"]] == ["Return on equity", "Net margin"]
        strength = bank["strength"]
        assert strength["score"] is None and strength["rank"] is None and strength["parts"] == []
        assert strength["note"].startswith("Not scored for the financial sector")
    assert _parts(scored["bank"]["profitability"])["Net margin"]["text"] == "12.0%"      # 1,200 of 10,000


# ── Financial strength ───────────────────────────────────────────────────────

@needs_node
def test_financial_strength_sets_net_debt_against_cash_flow(rules):
    scored = _score_all({
        "net_cash":   _stock(debt_m=500.0, cash_m=1000.0),
        "two_years":  _stock(debt_m=5000.0, cash_m=1000.0, ocf_m=2000.0),
        "no_flow":    _stock(debt_m=5000.0, cash_m=1000.0, ocf_m=-100.0),
        "patchy_fcf": _stock(trends=_trends(free_cash_flow=[1200.0, -300.0, 1300.0, 1400.0, 1500.0])),
    })

    def debt(name):
        return _parts(scored[name]["strength"])["Net debt"]

    assert (debt("net_cash")["score"], debt("net_cash")["text"]) == (10, "none: cash exceeds debt")
    assert debt("two_years")["text"] == "2.0 years of operating cash flow"
    assert debt("two_years")["score"] == _banded(rules, "net_debt_to_cash_flow_years", 2.0)
    assert (debt("no_flow")["score"], debt("no_flow")["text"]) == (0, "no operating cash flow to repay it")

    fcf = _parts(scored["patchy_fcf"]["strength"])["Free cash flow"]
    assert fcf["text"] == "positive in 3 of 4 years"
    assert fcf["score"] == _banded(rules, "positive_fcf_share", 0.75)


# ── Valuation and moat ───────────────────────────────────────────────────────

@needs_node
def test_valuation_is_scored_only_when_the_screener_stands_behind_the_value(rules):
    scored = _score_all({
        "cheap":   _stock(discount_pct=30.0, valuation_label="Undervalued"),
        "dear":    _stock(discount_pct=-79.0, valuation_label="Highly Overvalued"),
        "flagged": _stock(rating="low_confidence"),
        "unrated": _stock(rating="not_rated", discount_pct=None, intrinsic_value=None),
    })
    cheap = scored["cheap"]["valuation"]
    assert cheap["parts"][0]["text"] == "30.0% below"
    assert cheap["score"] == _banded(rules, "discount_pct", 30.0)
    assert cheap["rank"] == "Undervalued"                 # the screener's own label, not High, Medium or Low
    dear = scored["dear"]["valuation"]
    assert (dear["parts"][0]["text"], dear["score"]) == ("79.0% above", 0)
    for name, reason in (("flagged", "low confidence"), ("unrated", "does not rate")):
        pillar = scored[name]["valuation"]
        assert pillar["score"] is None and pillar["parts"] == [] and reason in pillar["note"], name


@needs_node
def test_moat_score_comes_from_the_moat_analysis():
    scored = _score_all({
        "rated":    _stock(moat="Wide", moat_score=8.14),
        "none_yet": _stock(moat=None, moat_score=None),
    })
    assert (scored["rated"]["moat"]["score"], scored["rated"]["moat"]["rank"]) == (8.1, "Wide")
    assert scored["none_yet"]["moat"]["score"] is None and scored["none_yet"]["moat"]["rank"] is None


# ── The snapshot and the page ────────────────────────────────────────────────

@needs_node
def test_every_snapshot_record_scores_cleanly():
    rows = _node(
        "const stocks = require(input).stocks;\n"
        "console.log(JSON.stringify(stocks.map(s => "
        "({ticker: s.ticker, sector: s.sector, basis: s.basis, quality: Quality.score(s)}))));",
        str(SNAPSHOT),
    )
    keys = _node("console.log(JSON.stringify(Quality.PILLARS));")
    assert len(rows) > 400
    for row in rows:
        ticker, pillars = row["ticker"], row["quality"]["pillars"]
        assert [pillar["key"] for pillar in pillars] == keys, ticker
        assert row["quality"]["scores"] == [pillar["score"] for pillar in pillars], ticker
        for pillar in pillars:
            for value in [pillar["score"]] + [part["score"] for part in pillar["parts"]]:
                assert value is None or 0 <= value <= 10, (ticker, pillar["key"], value)
            assert (pillar["score"] is None) == (pillar["rank"] is None), (ticker, pillar["key"])
            for part in pillar["parts"]:
                assert part["label"] and part["text"], (ticker, pillar["key"])
                assert not re.search(r"NaN|undefined|Infinity|null", part["text"]), (ticker, part)
        if row["basis"] == "earnings" or row["sector"] == "Financial Services":
            assert row["quality"]["scores"][keys.index("strength")] is None, ticker


@needs_node
def test_every_band_is_described_on_the_page(rules):
    rows = _node("console.log(JSON.stringify(Quality.describeRules()));")
    assert len(rows) == len(rules["bands"]), "a band was added or removed without updating the table of rules"
    assert all(row["pillar"] and row["part"] and row["zero"] and row["full"] for row in rows)
    by_part = {row["part"]: row for row in rows}
    assert len(by_part) == len(rows)
    assert by_part["Net debt, in years of operating cash flow"]["full"] == "none: cash exceeds debt"
    assert by_part["Fiscal years with positive free cash flow"]["full"] == "every year"
    assert by_part["Share price against intrinsic value"]["zero"].endswith("above it or more")


def test_stock_page_draws_the_scores_from_the_shared_rules():
    html = STOCK_PAGE.read_text(encoding="utf-8")
    tag = '<script src="quality.js"></script>'
    assert tag in html, "the stock page no longer loads the scoring rules"
    assert html.index(tag) < html.index("Quality.score(stock)"), "the rules must load before the page uses them"
    assert "drawRadar(document.getElementById('radar-canvas'), quality.scores" in html
    assert "Quality.describeRules()" in html, "the page should write its table of rules from the rules themselves"
    assert "computeSpiderScores" not in html, "the old proxy scores should be gone, not kept beside the new ones"


@needs_node
def test_radar_labels_follow_the_pillar_order():
    html = STOCK_PAGE.read_text(encoding="utf-8")
    match = re.search(r"var SPIDER_LABELS = \[(.*?)\];", html, re.S)
    assert match, "SPIDER_LABELS not found in the stock page"
    # Labels are broken over two lines for the chart: 'Predict-\nability', 'Economic\nMoat'
    on_page = [label.replace("-\\n", "").replace("\\n", " ").lower() for label in re.findall(r"'([^']*)'", match.group(1))]
    labels = _node("console.log(JSON.stringify(Quality.score(input).pillars.map(p => p.label)));", _stock())
    assert on_page == [label.lower() for label in labels]


# ── The screener table ───────────────────────────────────────────────────────

def _table_function(html, name):
    """One top-level function from the screener page's script, as source."""
    match = re.search(rf"^    function {name}\(.*?^    }}\n", html, re.S | re.M)
    assert match, f"{name} not found in the screener page"
    return match.group(0)


def _table(body, payload=None):
    """Run `body` under Node beside the table's own scoring, filter and sort functions.

    The page's state is there to set: `sortCol`, `sortDir` and `filterHigh` (the pressed chips).
    """
    html = SCREENER.read_text(encoding="utf-8")
    functions = "".join(_table_function(html, name) for name in
                        ("addQualityScores", "scoreOf", "scoresHigh", "sortValue", "compareStocks"))
    return _node(
        "var sortCol = 'discount_pct', sortDir = -1, filterHigh = [], highScore = Quality.RULES.rank.high;\n"
        f"{functions}\n{body}",
        payload,
    )


def test_screener_table_draws_the_scores_from_the_shared_rules():
    html = SCREENER.read_text(encoding="utf-8")
    tag = '<script src="quality.js"></script>'
    assert tag in html, "the screener no longer loads the scoring rules"
    assert html.index(tag) < html.index("Quality.score(s)"), "the rules must load before the page uses them"
    assert "Quality.RULES.rank.high" in html, "the chips' threshold should come from the rules"
    assert '<span id="qf-threshold"></span>' in html, "the threshold beside the chips is written from the rules, not typed in"
    assert "Quality.PILLARS.forEach" in html, "the score cells should follow the rules' pillar order"


@needs_node
def test_score_columns_and_chips_follow_the_pillar_order():
    html = SCREENER.read_text(encoding="utf-8")
    pillars = _node("console.log(JSON.stringify(Quality.score(input).pillars.map(p => [p.key, p.label])));", _stock())
    columns = re.findall(r'<th data-col="[^"]*" data-pillar="(\w+)" class="col-q">(.*?)</th>', html)
    chips = re.findall(r'<button type="button" data-pillar="(\w+)" aria-pressed="false">(.*?)</button>', html)
    # Two headers are set on two lines: 'Economic <br>Moat'
    assert [[key, re.sub(r"\s*<br>\s*", " ", label)] for key, label in columns] == pillars
    assert [list(chip) for chip in chips] == pillars


@needs_node
def test_table_sorts_on_the_figure_behind_each_column():
    stocks = [
        _stock(ticker="WIDE", moat="Wide", moat_score=8.0, discount_pct=15.0, valuation_label="Slightly Undervalued"),
        _stock(ticker="BOTH", moat="Wide-Narrow", moat_score=7.0, discount_pct=40.0, valuation_label="Highly Undervalued"),
        _stock(ticker="NARR", moat="Narrow", moat_score=6.0, discount_pct=0.0, valuation_label="Fairly Valued"),
        # Four years of cash flow to clear its net debt: a lower financial strength score than the rest
        _stock(ticker="DEBT", moat="Narrow", moat_score=5.5, discount_pct=5.0, debt_m=9000.0),
        # A bank has no financial strength score at all
        _stock(ticker="BANK", moat="Narrow", moat_score=5.0, discount_pct=20.0, sector="Financial Services", basis="earnings"),
    ]
    order = _table(
        "addQualityScores(input);\n"
        "const out = {};\n"
        "for (const [col, dir] of [['moat', -1], ['valuation_label', -1], ['q:strength', -1], ['q:strength', 1], ['ticker', 1]]) {\n"
        "  sortCol = col; sortDir = dir;\n"
        "  out[col + ' ' + dir] = input.slice().sort(compareStocks).map(s => s.ticker);\n"
        "}\n"
        "console.log(JSON.stringify(out));",
        stocks,
    )
    # A label is ranked by the figure behind it. By the alphabet, Wide-Narrow would outrank Wide
    # and Slightly Undervalued would outrank Highly Undervalued.
    assert order["moat -1"] == ["WIDE", "BOTH", "NARR", "DEBT", "BANK"]
    assert order["valuation_label -1"] == ["BOTH", "BANK", "WIDE", "DEBT", "NARR"]
    # Three stocks are level on financial strength: the larger discount comes first, whichever
    # way the column runs. The stock with no score is last both ways.
    assert order["q:strength -1"] == ["BOTH", "WIDE", "NARR", "DEBT", "BANK"]
    assert order["q:strength 1"] == ["DEBT", "BOTH", "WIDE", "NARR", "BANK"]
    assert order["ticker 1"] == ["BANK", "BOTH", "DEBT", "NARR", "WIDE"]


@needs_node
def test_chips_keep_only_stocks_scoring_high_on_every_pressed_pillar(rules):
    high = rules["rank"]["high"]
    band = rules["bands"]["discount_pct"]
    at_high = band["zero"] + (band["full"] - band["zero"]) * high / 10      # the discount that scores exactly High
    bank = dict(sector="Financial Services", basis="earnings")
    stocks = [
        _stock(ticker="BOTH", discount_pct=at_high, moat_score=high),
        _stock(ticker="CHEAP", discount_pct=at_high, moat_score=high - 0.1),
        _stock(ticker="MOAT", discount_pct=at_high - 1, moat_score=high),
        _stock(ticker="FLAG", rating="low_confidence", moat_score=9.0),     # valuation withheld
        _stock(ticker="BANK", discount_pct=at_high, moat_score=high, **bank),   # no financial strength score
    ]
    kept = _table(
        "addQualityScores(input.stocks);\n"
        "const out = {};\n"
        "for (const pressed of input.pressed) {\n"
        "  filterHigh = pressed;\n"
        "  out[pressed.join('+')] = input.stocks.filter(scoresHigh).map(s => s.ticker);\n"
        "}\n"
        "console.log(JSON.stringify(out));",
        {"stocks": stocks, "pressed": [[], ["valuation"], ["moat"], ["valuation", "moat"], ["strength"]]},
    )
    assert kept[""] == ["BOTH", "CHEAP", "MOAT", "FLAG", "BANK"]            # nothing pressed, nothing removed
    assert kept["valuation"] == ["BOTH", "CHEAP", "BANK"]                   # at the threshold is High; a point under is not
    assert kept["moat"] == ["BOTH", "MOAT", "FLAG", "BANK"]
    assert kept["valuation+moat"] == ["BOTH", "BANK"]                       # every pressed pillar, not any one of them
    assert kept["strength"] == ["BOTH", "CHEAP", "MOAT", "FLAG"]            # no score is not a pass


@needs_node
def test_chips_on_the_snapshot_agree_with_the_scores():
    out = _table(
        "const stocks = require(input).stocks, keys = Quality.PILLARS;\n"
        "addQualityScores(stocks);\n"
        "const rows = stocks.map(s => {\n"
        "  const passes = {};\n"
        "  for (const key of keys) { filterHigh = [key]; passes[key] = scoresHigh(s); }\n"
        "  filterHigh = keys; passes.all = scoresHigh(s);\n"
        "  return {ticker: s.ticker, sector: s.sector, basis: s.basis, rating: s.rating, scores: Quality.score(s).scores, passes};\n"
        "});\n"
        "console.log(JSON.stringify({keys, high: highScore, rows}));",
        str(SNAPSHOT),
    )
    keys, high, rows = out["keys"], out["high"], out["rows"]
    assert len(rows) > 400
    for row in rows:
        expected = {key: score is not None and score >= high for key, score in zip(keys, row["scores"])}
        assert {key: row["passes"][key] for key in keys} == expected, row["ticker"]
        assert row["passes"]["all"] == all(expected.values()), row["ticker"]
        if row["basis"] == "earnings" or row["sector"] == "Financial Services":
            assert not row["passes"]["strength"], row["ticker"]
        if row["rating"] != "rated":
            assert not row["passes"]["valuation"], row["ticker"]
    # Every chip is a real screen: it keeps some of the index and removes some
    for key in keys:
        kept = sum(row["passes"][key] for row in rows)
        assert 0 < kept < len(rows), key
