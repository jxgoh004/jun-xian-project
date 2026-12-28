# Project: S&P 500 DCF Screener

A pre-computed stock screener that runs the same DCF model as the interactive calculator across all ~500 S&P 500 companies and presents the results as a filterable, sortable table. The goal is to let someone quickly scan for potentially undervalued stocks without manually running each one through the calculator.

## What it demonstrates

The screener shows the same DCF methodology operating at scale — a batch pipeline that fetches financials for every S&P 500 ticker, applies the same opinionated model choices (method selection, beta-driven discount rate, multi-phase growth), and produces a static snapshot that loads instantly in the browser with no backend required.

## How it works

1. **Batch pipeline** (`scripts/fetch_sp500.py`) — fetches all S&P 500 tickers from Wikipedia, then for each ticker:
   - Pulls financials via `YahooFinanceFetcher`, and the 5-year EPS growth estimate and beta via `FinVizFetcher` (reachable from GitHub Actions; falls back to Yahoo). Each record stores `growth_source` so consumers know where the growth rate came from
   - Also writes `calculator_cache.json`, a slim per-ticker snapshot the calculator reads for FinViz growth and as its offline fallback
   - Applies the same 20-year multi-phase DCF logic as the calculator, including the Years 1–5 growth cap from `shared/dcf_rules.py`. `growth_1_5_pct` stays the source figure; `growth_applied_pct` is what the DCF used and `growth_capped` says whether they differ (the stock page shows both when they do). `tests/test_dcf_consistency.py` checks the Python and JavaScript DCF agree
   - Computes discount percentage vs. current price and a valuation label
   - Applies the sector basis and plausibility rating from `shared/dcf_rules.py` (`value_stock()`):
     - **Financial Services** — valued on trailing net income (`method: "ni"`, `basis: "earnings"`) with no debt or cash adjustment, because a bank's cash flow and debt are not what they are for an ordinary company
     - **REITs** (industry starting "REIT", not the whole Real Estate sector — brokers and data providers there are valued normally) — `basis: "not_rated"`, no intrinsic value: a REIT needs funds from operations, which the data sources do not provide
     - **A negative base** — the model discounts cash coming in, so a stock whose selected figure is negative gets no intrinsic value and `rating: "not_rated"`. `rating_reason` is `negative_cash_flow` for a profitable company whose selected cash flow is negative, and `negative_earnings` for a loss-maker with no positive free cash flow or a financial company with no profit. The record keeps `method` and `basis`, so the pages can say which figure was negative — see "A negative cash flow base" below
     - Every stock gets `rating` (`rated` / `low_confidence` / `not_rated`) and `rating_reason`. A value that is negative (debt outweighs a positive cash flow), over 3× the price or under 1/3 of it is `low_confidence`; the thresholds are published in `data.json` under `model`
   - Adds two fields for the stock page's model comparison: `normalized_fcf_m` (trailing operating cash flow less the average capital spending of the periods on record) and `multiples` (the company's own median P/E, P/S and P/B over up to four fiscal years, each applied to today's per-share figure). `multiples` comes from `market_multiples()` in `shared/fetchers/yahoo_finance.py`, the function behind the calculator's live API, so the field has the same shape and the same rules in both places — see "Model comparison (stock page)" below for what it costs the run
   - Stores, for each of the three bases, which period the figure covers (`ocf_basis`, `ocf_period_end` and the same for `fcf` and `ni`) — see "Trailing figures" below
   - Writes all results to `docs/projects/screener/data.json`

2. **Static data snapshot** — `data.json` is committed to the repo and served via GitHub Pages. It contains per-stock fields: ticker, company name, sector, current price, intrinsic value, discount %, DCF method used, and a full set of financial metrics (P/E, beta, ROE, debt/equity, etc.)

3. **Stock overview page** (`stock.html`) — clicking a screener row deep-links to a per-stock page that shows:
   - A model comparison chart under the headline value: seven models' value per share against the price — see "Model comparison (stock page)" below
   - Key financial snapshot (market cap, P/E, EPS, book value, etc.)
   - Six quality scores (predictability, profitability, growth, economic moat, financial strength, valuation) as a radar chart, each listed beside it with the figures it rests on — see "Quality scores" below
   - Embedded TradingView price chart
   - DCF result summary

## Model comparison (stock page)

Under the headline value, a bar chart sets seven models' value per share against the share price, so the intrinsic value above it is read as one of several rather than as the answer. It is the calculator's chart: both pages load `docs/shared/model-comparison.js` and `model-comparison.css`, so the DCF engine, the rows, the reasons and the markup cannot drift apart. This page hands the module one snapshot record (`ModelComparison.fromSnapshot(stock, model)`) and its own words (`snapshotText(stock)`), and nothing else. The page stays static: every figure comes from `data.json`.

Two families, as on the calculator:

- **Discounted cash flow** — the screener's 20-year model on operating cash flow, free cash flow, normalized FCF and net income, at the rates the screener applied to the stock (`growth_applied_pct`, half of it, then 4%; `discount_rate_pct`). The line above the rows states those rates. The row the intrinsic value comes from is flagged BASIS and shows the snapshot's own figure, so it cannot differ from the headline by a rounded cent. No row is a button: this page has no inputs to switch
- **What the market has paid** — the company's own median P/E, P/S and P/B over up to four fiscal years, applied to today's earnings, sales and book value per share. No growth or discount rate enters, so it is an independent check on the first family

The seven rows are always there, in the same order. A row without a value says why in place of a bar:

| Case | What the chart shows |
|---|---|
| Financial company (`basis: "earnings"`) | Only the net income row is run, with no debt or cash adjustment; the other three bases read "not used for financial companies". The three multiples are drawn |
| REIT (`basis: "not_rated"`) | No cash flow row ("not used for REITs") and no earnings multiple: reported earnings are after property depreciation and swing with property sales, which is the reason the screener asks for funds from operations (in the December 2026 snapshot UDR's P/E by year read 186, 29, 158, 35). The sales and book value multiples are drawn |
| Low confidence | Drawn like any other stock. A bar beyond three times the price (`model.plausible_max_price_multiple`) is cut off at the axis with a notched end, so it cannot flatten the rest; a value below zero has no bar and its row reads "below zero after debt" |
| Loss-maker the screener does not rate | Each base with a positive figure is still discounted and labelled as what it is. The BASIS row says why there is no intrinsic value ("negative (−$2.04B), so a DCF does not apply") |
| Profitable company on a negative base (`rating_reason: "negative_cash_flow"`) | The BASIS row is still the base the screener selects and says why it has no value ("negative (−$5.16B), so a DCF does not apply"). Every other base with a positive figure is discounted and labelled as what it is, and the three multiples are drawn, so the visitor sees what each would give without the screener picking one. No row draws a value from a negative figure, on this page or the calculator |
| A multiple that cannot be computed | The calculator's reasons: fewer than three usable years on record, or a figure at or below zero today |
| Record written before the two fields existed | "not in the nightly snapshot yet" on normalized FCF and on the three multiples |
| Multiples not asked for, or refused, in the latest run | "not fetched in the latest nightly run" |
| No model with a value | The panel is not shown |

With the two fields in place, 502 of the 503 stocks in the December 2026 index drew the chart and 275 had all seven models, in a run of the job from a local machine. Which stocks have no multiples moves with what Yahoo reports. The 10 December 2026 snapshot has six: four listed for under nine months, and EchoStar and Rocket, whose reported share counts differ more than threefold across the four years, which the guard in `get_multiple_history()` refuses (`MULTIPLE_MAX_SHARE_SWING`). Travelers was refused in the local run and on the first night, when one year's share count came back 100 times the others, and has had multiples since.

**What the two fields cost the nightly job** — about five minutes a night. Normalized FCF comes from statements the job already loads: no extra request. The multiples need a ticker's monthly prices, one more Yahoo request per ticker (12 instead of 11). Measured twice in December 2026:

- **From a local machine, before the change went in** — the job over the whole index: 0.11 seconds a ticker inside the extra call, under a minute in all, with no rate-limit message and no price request refused in 503 tickers
- **On GitHub's runners, after** — the data step took 20.0, 22.6, 26.2 and 24.4 minutes on the first four nights with the fields (7 to 10 December; 23.3 on average), against 15.3 to 22.7 minutes over the sixteen runs before (18.2 on average). That is about five minutes more, some 0.6 seconds a ticker and several times the local figure. Four runs are few, and the step already varied by several minutes from night to night, so the figure is rough. On all four nights the log has no rate-limit message, the stop rule below did not fire, and 497 of 503 stocks got multiples

`data.json` grew from 1.29 MB to 1.90 MB (205 KB to 282 KB compressed). The local run could not show how Yahoo treats the extra request from GitHub's addresses, so the job protects the valuations from it:

- **Stop rule** — a missing price history is rare in the S&P 500 (a company listed for under nine months), so five in a row (`MULTIPLES_GIVE_UP_AFTER`) means the request is being refused. `process_all()` then stops asking for the rest of the run and marks those records `{"available": false, "reason": "not_fetched"}`; the statement requests every valuation rests on go on as before
- **Failure is contained** — an error while computing either field is caught and leaves the record's valuation untouched
- **Switch** — `python scripts/fetch_sp500.py --no-multiples` leaves the multiples out by hand

Limits: the four cash flow rows share one growth and one discount rate, so they tend to sit above or below the price together, which is why the headline gives each family its own range instead of one median across all seven. "Typical" is a four-year memory, so a company whose multiple has re-rated for good reasons looks expensive or cheap against it. The Net income row starts from one figure on both pages: the snapshot's `ni_ttm_m` and the calculator's Net Income base come from the same getter (`get_trailing_bases()`), trailing net income from continuing operations, so for the same rates the row gives the same value (`tests/test_net_income_base.py`). The calculator reads it at the visit and the snapshot the night before, so the two part for a day when a quarter is reported. That figure is before minority owners' share; "Trailing figures" below says how it is read and what happens when Yahoo lacks a quarter. A night on which the multiples are not fetched shows the reason, not the previous night's figures.

## Trailing figures

The three bases of the DCF (operating cash flow, free cash flow, net income) are each read as "the trailing twelve months" by one rule, `YahooFinanceFetcher._trailing()`, and each carries the period it covers. The live API and the nightly job read all three from `get_trailing_bases()`.

**The rule**

1. Four consecutive quarters on record: their sum
2. A quarter missing among the four latest, or fewer than four on record: Yahoo's own trailing-twelve-month figure (`Ticker.ttm_cashflow`, `Ticker.ttm_income_stmt`), taken only when it is dated at the line's latest quarter or later
3. Otherwise the latest fiscal year (always, for a company that reports half-yearly)
4. No fiscal year either: the quarters there are, scaled to a year

Each record stores `ocf_basis`, `fcf_basis`, `ni_basis` (`"ttm"`, `"annual"` or `"annualised"`) and `ocf_period_end`, `fcf_period_end`, `ni_period_end` (ISO dates); `calculator_cache.json` carries the same six. The stock page's Financial Snapshot labels each figure from them: "Net Income (TTM to Sep 2026)", "Operating Cash Flow (fiscal year to Dec 2025)". A record without the fields names no period. `ni_ttm_m` keeps its name; `ni_basis` says when it is a fiscal year.

**What was measured** (Yahoo's statements on 20 December 2026 for all 503 stocks, against the 18 December snapshot)

Yahoo had no June 2026 quarter in 39 cash flow statements and 42 income statements. Before this rule the three figures disagreed about what to do: operating cash flow and net income summed the four quarters on record, which counts a quarter of last year in place of the missing one, and free cash flow fell back to the fiscal year. The 1.5× test that selects the base was comparing figures for different periods.

For 30 of the 39 the true twelve months can be rebuilt from SEC filings (fiscal year + year to date − the same year to date a year earlier). Each candidate against that figure:

| Candidate when a quarter is missing | Operating cash flow: exact / median gap / over 25% off | Net income: exact / median gap / over 25% off |
|---|---|---|
| Latest fiscal year | 2 / 11.0% / 8 | 2 / 14.6% / 9 |
| Sum of the four quarters on record (the old rule) | 0 / 7.4% / 7 | 1 / 8.3% / 4 |
| A year-old quarter in place of the missing one | 0 / 7.6% / 7 | 1 / 6.2% / 2 |
| Yahoo's trailing figure | 29 / 0.0% / 1 | 28 / 0.0% / 1 |

Amazon's net income: $134,779M filed and in Yahoo's trailing figure, $93,319M from the four quarters on record, $77,670M in the last fiscal year. The one miss is DuPont, part-way through a spin-off.

**Why this rule**

- **Yahoo's trailing figure when a quarter is missing** — it is the filed number for 29 of 30, where every alternative is a different period dressed as this one
- **Not Yahoo's trailing figure for every stock** — where no quarter is missing it equals the four-quarter sum for 97% to 98% of stocks on each base, and where it differs on net income after a spin-off it can be the wrong one (IFF: −$1,015M against $184M filed). It would also cost about 1,000 more requests a night; the rule as written costs 83
- **The fiscal year, not a scaled or patched sum, when there is no trailing figure** — a fiscal year is a real twelve months and can be labelled as one
- **Four filed quarters are never replaced.** Yahoo's cash flow statement stopped at March or June 2026 for Eversource, Regency Centers and General Motors while their income statement ran to September. Their cash flow figures stay the four quarters on record and are labelled with the quarter they end at. Yahoo's later-dated trailing figure matched GM's filing exactly ($23,415M), but for the other two the SEC's data has no cash flow for those quarters either, so the figure could not be checked

**What the net income line includes**

Yahoo has two lines with nearly the same name. The cash flow statement's "Net Income From Continuing Operations" is that statement's opening line: total net income, with a divested business and the gain on selling it included. The income statement's "Net Income Continuous Operations" is profit from continuing operations. They differed for 38 of 495 comparable stocks, 14 by more than 10%; for 19 the cash flow line equals total net income. Against filings, twelve months to September 2026:

| | Cash flow statement's line | Income statement's line | Filed, continuing operations |
|---|---|---|---|
| Martin Marietta | $2,299M | $824M | $824M |
| Kimberly-Clark | $3,335M | $1,780M | $1,780M |
| Occidental | $8,290M | $4,929M | $5,310M |
| Global Payments | −$1,223M | $226M | $200M |

The base, the loss test and the 1.5× test now read the income statement's line (`NI_ROWS`). A DCF projects the business that remains; a one-off gain on a sale, compounded for twenty years, is not a forecast. It also removes a guard: under IFRS the cash flow statement may open with pretax profit, which the old getter had to detect and swap out. Seven stocks with no net income row in the quarterly cash flow statement (Delta, MetLife, United among them) were getting the fiscal year labelled TTM; they now get a trailing figure (MetLife $3,379M → $5,169M).

The figure is still before minority owners' share. Taking that out would move 42 more values and matters most for asset managers (Blackstone $6,861M against $3,556M to shareholders); it was left as a separate decision.

**What moved** (the rule as implemented, replayed over the same night's statements)

- 41 of 503 intrinsic values move by more than 0.5%: median 9.3%, 20 by more than 10%, 14 by more than 25%
- 9 change base: Amazon, Cummins, Gartner and Illumina from free cash flow to operating cash flow (their net income had been understated, so the 1.5× test fired); Honeywell Aerospace, Kimberly-Clark, Martin Marietta, Occidental and Regency Centers the other way (net income from continuing operations is lower than the total the cash flow statement opens with, so the test now fires)
- 5 change rating: Amazon low confidence → rated; EOG, Gartner and Martin Marietta rated → low confidence; Vylor not rated → low confidence. Rated / low confidence / not rated: 375 / 63 / 65 → 373 / 66 / 64
- All three bases are trailing for 498 stocks. Fiscal year: Ferguson and Skydance (all three), FedEx (net income), Erie (operating cash flow, no quarterly row), FedEx Freight (both cash flows, no quarterly statement yet)

Limits: the multiples' per-share figures (`get_multiple_history`) and the trend charts' revenue, operating income and stock compensation still sum the four quarters on record across a gap; only the three bases follow this rule. Operating cash flow is the whole company's, so it still includes a divested business's cash until the quarters roll off. The counts under "A negative cash flow base" were taken before this rule and shift by a few stocks. `tests/test_trailing_figures.py` covers the rule, the fields and the labels.

## A negative cash flow base

The base is selected first (operating cash flow; free cash flow when earnings are negative or operating cash flow is more than 1.5 times net income) and then checked. When the selected figure is negative the stock is not rated: `base_not_rated_reason()` in `shared/dcf_rules.py`, applied by `value_stock()`. Before December 2026 the model ran anyway and published twenty years of discounted outflows less debt as a negative "intrinsic value", flagged low confidence with a note blaming debt.

In the 10 December 2026 snapshot this is 31 of 503 stocks:

- **27 on free cash flow** — 23 utilities, plus Oracle, Southwest, Norwegian Cruise Line and Williams. Operating cash flow is over 1.5 times net income, so free cash flow is selected, and capital spending is larger than operating cash flow. A regulated utility funds its network with debt and new shares by design; the outflow describes that funding, not what the shares are worth
- **4 on operating cash flow** — Bunge, Coherent, Super Micro and EchoStar: profitable on paper, with the cash absorbed by inventory and receivables. EchoStar's figure was positive (+$14.70) only because its net cash outweighed the outflows

What was decided, and why:

- **Not rated, with a reason of its own** (`negative_cash_flow`). Rated stays at 375; low confidence goes from 94 to 63 and not rated from 34 to 65. No rated stock's value changes, so the default ranking is untouched. It matches what the screener already did for a loss-maker with negative free cash flow and for a REIT: the model says it cannot answer
- **No move to another base.** Falling back to operating cash flow would rate 24 of the 31, 20 of them above the share price, on the figure the 1.5× rule had just set aside as inflated, and exactly where capital spending is heaviest. Falling back to net income would rate 13 and leave 14 under a third of the price; it would value a utility the way the screener values a bank. Either way the number's meaning would change stock by stock
- **Nothing is hidden.** The stock page's comparison chart draws the other bases and the three market-history values for these stocks, each labelled, and the note under the headline names the negative figure
- **`negative_value` now means one thing**: a positive base that debt outweighs (12 stocks in the same snapshot, Charter among them). The stock page's note for it was always written for that case

A value from the company's own historical multiples as the headline for these stocks was considered and left out: it sits near the price by construction, so it would enter the ranking as "fairly valued" beside DCF discounts that mean something else.

The calculator keeps the same selection and says so: the live API returns `base_not_rated_reason` from the same function, and the page shows a warning naming the negative figure. It still calculates, because every input there is the visitor's to change; the result is then labelled "Not a valuation". `tests/test_dcf_consistency.py` covers the rule, the API field and the page's offline copy of it.

A snapshot written before the rule keeps its old figures until the nightly job rewrites it (`test_snapshot_matches_the_rules` checks such a record against the old rule, and the chart draws no value from a negative figure either way).

## Quality scores (stock page)

Six scores from 0 to 10. The rules live in `quality.js` (`Quality.score(stock)`), which has no page code in it: `stock.html` loads it and the tests run it under Node. Scores are computed in the browser from the record already in `data.json`, so the nightly snapshot did not have to change.

| Pillar | Parts (each scored 0–10; the pillar is their plain average) |
|---|---|
| Predictability | The gap between the best and worst fiscal year's growth, for revenue, operating income and operating cash flow |
| Profitability | Return on invested capital, return on equity, operating margin, free cash flow margin |
| Growth | Analysts' expected earnings growth; revenue growth a year over the fiscal years on record |
| Economic Moat | The moat analyzer's score and label (`moat_score`, `moat`), with a link to the moat page |
| Financial Strength | Net debt in years of operating cash flow; the share of fiscal years with positive free cash flow |
| Valuation | The discount to intrinsic value. Shows the screener's valuation label in place of High / Medium / Low |

- **Bands** — each part runs on a straight line between the figure that scores 0 and the figure that scores 10 (`Quality.RULES.bands`). 7 or more reads High, 4 or more Medium, anything lower Low. The page's "How the scores are built" table is written from `RULES`, so it cannot drift from the code
- **Calibration** — round numbers. Where a measure has a natural end the band uses it (no net debt scores 10; free cash flow positive every year scores 10; a price half of intrinsic value scores 10). The predictability bands were set on the December 2026 snapshot so that about a third of the index reads High, a third Medium and a third Low; the others so the middle company lands near the middle of the scale
- **Predictability is measured on growth rates, not margins** — steadiness in margin points flatters thin-margin businesses. In the December 2026 snapshot Walmart's operating margin moved one point in four years and Microsoft's five, yet Walmart's operating income growth ranged from +2% to +32% a year against Microsoft's +17% to +24%. Growth of the line itself treats both alike (`test_thin_and_fat_margins_are_judged_alike`)
- **Withheld rather than invented** — a part with nothing to measure has no score and is left out of the average: fewer than three fiscal years on record; return on equity when equity is negative; Financial Strength for the financial sector (a bank's debt is raw material); Valuation when the screener's rating is low confidence or not rated. A line at or below zero in any fiscal year scores 0 for predictability
- **Financial sector** (sector Financial Services, the same test as the valuation basis) — predictability uses revenue and net income; profitability uses return on equity and net margin
- **Return on invested capital** — defined as in `economic-moat/moat_scoring.py`: the latest fiscal year's operating income after 21% tax, over equity plus debt less cash, where cash can remove at most half. A test checks the two agree on every snapshot record. Margins and return on equity are the latest twelve months

Limits: Yahoo provides four fiscal years, so "predictable" means over those years, not a business cycle, and one unusual year (a tax deposit, a legal charge) moves a score. One scale serves every sector, so utilities and property companies, which borrow heavily by design, score low on Financial Strength. Berkshire Hathaway scores 0 on predictability because the revenue and net income Yahoo reports for it include investment gains and losses.

## Quality scores in the table (index.html)

The screener table loads the same `quality.js` and scores every record once in the browser when the snapshot arrives (a few milliseconds for the whole index), so `data.json` still carries no scores and the rules stay in one file.

- **Columns switch** — "Valuation" (price, intrinsic value, discount, basis, valuation label, moat label) or "Quality scores" (the six pillars, each a bar on the 0–10 scale beside the score). Every track is the same width, so a score draws the same length under every pillar. A cell's tooltip lists the parts the score rests on, as the stock page does. Switching columns keeps the rows and their order; when the sorted column is out of view, a note beside the switch names it
- **Sorting** — a score column sorts like any other. A stock with no score on the sorted pillar goes last in both directions, and stocks level on the sorted column are ordered by discount, largest first, then ticker. The moat and valuation score columns sort on the same keys as the Moat and Discount % columns (the same order), so the arrow carries across the switch. Labels are ranked by the figure behind them, moat labels by moat score and valuation labels by discount, not by the alphabet
- **Chips** — "Scores 7 or more on", one chip per pillar. Any number can be pressed and a stock must pass every pressed one. The threshold is `Quality.RULES.rank.high`, the line that reads High on the stock page, applied to all six scores alike. For Valuation that is a price at least 20% below intrinsic value, stricter than the "Slightly Undervalued" label, which starts at 10%. The chips filter the heat map as well as the table
- **No score is not a pass** — a pressed pillar with no score removes the stock: every bank when Financial Strength is pressed, every flagged or unrated stock when Valuation is. A line beside the chips counts the stocks that dropped out for that reason, so an absence is not read as a low score
- Without `quality.js` the page is still the valuation table: the switch and the chips stay hidden

## The screen in the address bar (index.html)

The screener is used in a loop: narrow the list, open a stock, come back, open the next one. So the visitor's screen is held in the page's query string, written as they change it and read when the page loads. Opening a stock and coming back, or passing the link on, lands on the same list in the same order.

| Parameter | Holds | Left out when |
|---|---|---|
| `q` | Search text | empty |
| `sector` | Sector | all sectors |
| `moat` | Moat label | all moats |
| `rating` | Rating tab: `rated`, `low_confidence` or `not_rated` | Rated |
| `high` | Pressed chips: pillar keys joined by commas | none pressed |
| `cols` | `quality` for the score columns | the valuation columns |
| `sort` | Sorted column, by its `data-col` (`q:growth` for a score) | Discount % |
| `dir` | `asc` | descending |
| `view` | `map` for the heat map | the table |
| `size` | `equal` for the heat map's cells | sized by market cap |

`index.html?high=moat,valuation&cols=quality&sort=q:growth` is the stocks scoring 7 or more on moat and valuation, shown as quality scores, highest growth score first.

- **The starting screen is the bare address** — a parameter appears only where the screen differs from the one a first-time visitor sees. That screen is not written down twice: `defaultScreen` is taken from the state's own starting values. A part left out of a link means its starting value, so changing a starting value changes where old links lead (a test pins them)
- **Written in place** — `saveScreen()` runs at the end of `renderTable()`, the redraw every change to the screen ends in (the heat map's size switch redraws only the map, so it calls it itself). It uses `history.replaceState`, so changing a filter adds no step to the browser's history and Back still leaves the screener in one step. The chips are written in a fixed order, so one screen has one address
- **Values the page does not recognise are passed over, not an error** — `knownValues()` reads what each control can be set to off the control itself (the tabs, chips, switches, column headers and moat options), so the address can ask for what a click could and nothing else. Anything else keeps its starting value and is dropped from the address on the next redraw. The sectors are named by the data, so the sector is checked when the data arrives (`populateSectors()`): a sector that has left the index opens all sectors
- **Read before anything can be clicked** — the address is read when the page loads, not when the data arrives, so text typed into the search box while the data is on its way is not overwritten
- **Back from a stock** — `stock.html` sets its "Back to the screener" link from `document.referrer`: when the visitor came from the screener, that is the screener's address with the screen in it. It works the same inside the portfolio hub's iframe, and it leaves stock links clean (`stock.html?ticker=AAPL` and nothing else). Opened any other way (a link passed on, the pattern scanner), the link is the plain screener. The browser's own Back button returns to the same screen too, because the screen is in the address it goes back to
- **Inside the hub** — the screen is in the iframe's address, so the hub's own URL stays `#screener`. A link that should open on a particular screen has to point at `projects/screener/index.html?…` directly
- **Adding a piece of state** — a name in `screenParams()`, a line in `readScreen()`, what it can be set to in `knownValues()`, and its name in the `STATE` list of `tests/test_screener_url_state.py`

Limits: the scroll position is not kept, so a long list comes back at its top. Leaving for the hub's home page and reopening the screener starts a fresh screen. A browser set to withhold the referrer gets the plain screener from the "Back to the screener" link (its own Back button still returns to the screen). The moat page's own "← Screener" link is still the plain screener.

## Key files

```
scripts/fetch_sp500.py              # Batch DCF runner — regenerates data.json
docs/projects/screener/
  index.html                        # Screener table UI
  stock.html                        # Per-stock overview page
  quality.js                        # Quality score rules for the stock page and the table (no page code)
  data.json                         # Static snapshot of ~500 S&P 500 DCF results
docs/shared/
  model-comparison.js               # DCF engine and model comparison chart, shared with the calculator (no page code but the tooltip)
  model-comparison.css              # The chart's styles
shared/fetchers/yahoo_finance.py    # market_multiples(): the snapshot's and the live API's `multiples` field
tests/test_quality_scores.py        # Quality score rules, and the table's sorting and chips, run under Node
tests/test_screener_url_state.py    # The screen in the address bar: written, read back, and the stock page's way back
tests/test_screener_phone_columns.py # Discount % on the first phone screen: the column's two copies stay in step
tests/test_reduced_motion.py        # Reduced motion on every page: the stylesheets, and the ring, radar and count-up run under Node
tests/test_model_comparison.py      # The chart on both pages, run under Node, and a sweep of every snapshot record
tests/test_multiple_history.py      # Multiples calculation, the API field, the nightly snapshot field and the stop rule
tests/test_net_income_base.py       # Trailing net income: one getter for the snapshot's ni_ttm_m and the calculator's Net Income base
tests/test_trailing_figures.py      # One rule for the three bases when Yahoo lacks a quarter, and the period each figure is labelled with
```

## UI layout (index.html)

- **Search + filters** — text search by ticker/company, sector dropdown, sort by discount % or other metrics
- **Quality chips** — a second row of filters, "Scores 7 or more on" with one chip per quality pillar — see "Quality scores in the table" above
- **Rating tabs** — Rated (default), Low confidence, Not rated. Flagged and unrated rows show the reason in place of a valuation label ("Cash flow is negative" for a negative base). A text search looks across all three tabs. The Columns switch (Valuation or Quality scores) sits at the end of this row
- **Sector strip** — bars in the cobalt band at the top, one per sector, ranked by the median discount of its rated stocks and drawn up or down from a line that stands for the share price, like the project's picture on the landing page (no bar when fewer than five are rated). Clicking a sector filters the table to it and turns its bar yellow. An "Open the heat map" button sits beside the title; below 1100px the strip scrolls sideways
- **Heat map view** — opened from the button beside the title ("Back to the table", in the same place, returns); it swaps the table for a treemap of every stock, grouped by sector and coloured by discount to intrinsic value (seven steps from crimson to cobalt; hatched = low confidence, blank = not rated). Each sector header shows the median discount of its rated stocks (hidden when fewer than five are rated) and zooms to that sector when clicked. Cells can be sized by market cap or equally, link to the stock page, and show a tooltip on hover or focus. `index.html?view=map` opens straight on the map (one of the address parameters above). The treemap layout (`squarify`) is hand-written — no charting library
- **Results table** — each row shows ticker, company, sector, current price, intrinsic value, discount %, valuation label (Undervalued / Fair / Overvalued / Highly Overvalued), and key ratios; with the columns switched, the six quality scores take the place of the valuation columns
- **Phones** — at 640px and narrower the Sector, Basis and Moat columns are dropped and the table scrolls sideways. Discount % is shown beside the company there, so the first screen is Ticker, Company and Discount %, the column the list is ranked by; Price, Intrinsic Value and Valuation follow by scrolling. A table cannot reorder its columns, so the column is in the markup twice (`.col-disc-phone` before Price, `.col-disc-wide` after Intrinsic Value), each row's two cells come from `discountCell()`, and CSS shows one of them at any width
- Clicking a row navigates to `stock.html?ticker=<SYMBOL>`; its "Back to the screener" link comes back to the same screen — see "The screen in the address bar" above

## Design notes

- The screener is a **read-only, static page** — all filtering and sorting is done client-side in JS against the loaded JSON. No backend call needed
- The batch script is run periodically (nightly via GitHub Actions or manually) to keep the snapshot fresh
- Valuation labels are derived from the discount percentage: heavily negative means overvalued; positive means the model sees upside
- A visitor whose system asks for reduced motion gets the stock page's radar and moat ring drawn finished and no transitions. The table page has no CSS motion to turn off
- Follows the landing page's look: Jost, a cobalt `#2337e0` band at the top (this project's colour there), then white and pale `#eef0f8` bands with ink `#17153b` text. Cobalt means below the model's value and crimson `#c4122f` above it, in the table, the heat map and the stock page; yellow `#ffc21a` marks what is selected or can be opened. The model comparison chart keeps the shared stylesheet's old colours on the calculator; the stock page sets its own through the custom properties on `.range-card`
