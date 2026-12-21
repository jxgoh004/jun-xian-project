# Project: True Value Finder — Intrinsic Value Calculator

An interactive DCF (Discounted Cash Flow) calculator that computes a per-share intrinsic value estimate for any publicly traded stock. The user enters a ticker symbol; the app fetches live financial data and populates all inputs automatically, so the analysis takes seconds rather than hours.

## What it demonstrates

Jun Xian built this to show how finance domain knowledge can be encoded into a practical tool — not just a formula, but opinionated choices about method selection, growth rate sourcing, and discount rate derivation that a value investor would actually care about.

## How it works

1. **Data fetch** — the frontend calls `GET /api/fetch-stock/<symbol>` (Flask backend). The server pulls TTM/annual financials, beta, share count and analyst growth estimates from Yahoo Finance. FinViz blocks automated requests from the API host, so the API never calls it.

2. **Method auto-selection** — the calculator picks the most appropriate cash flow base:
   - Operating Cash Flow (OCF) by default
   - Free Cash Flow (FCF) when earnings are negative or OCF > 1.5× Net Income
   - Net Income and Normalized FCF are available as manual alternatives. Net Income is trailing twelve months, like the other bases, and all three are read by one rule (see "Trailing figures" and "Net income basis" below)
   - **Financial companies** (sector Financial Services): Net Income is pre-selected, and Total Debt and Cash are set to 0 — the screener's treatment, decided by `sector_basis()` in `shared/dcf_rules.py` and returned by the API as `basis: "earnings"`. **REITs** come back as `basis: "not_rated"` and the page shows a caution
   - **A negative pre-selected base** — the selection is not changed to find a positive figure. When the selected cash flow is negative for a profitable company (free cash flow at a utility, operating cash flow absorbed by inventory), the API returns `base_not_rated_reason: "negative_cash_flow"` from `base_not_rated_reason()` in `shared/dcf_rules.py`, the rule that leaves the stock not rated in the screener. The page shows a warning naming the figure and why that base was selected; the visitor can still calculate or pick another base
   This mirrors how an analyst would manually decide which line to discount.

   **Normalized FCF** = TTM OCF − average capex over every period Yahoo provides (TTM + up to four fiscal years). It smooths a temporary capex surge, such as a data-centre build-out, that would otherwise depress reported FCF. It is never auto-selected: whether capex is "growth" or "maintenance" is the user's judgment call. Computed in `YahooFinanceFetcher.get_normalized_free_cash_flow()`; not available when the page falls back to the nightly screener cache.

3. **20-year multi-phase DCF model**
   - Years 1–5: primary growth rate (S&P 500 tickers: FinViz 5Y EPS estimate, taken from the nightly screener snapshot `../screener/calculator_cache.json` when its `growth_source` is `finviz_5y`; otherwise Yahoo analyst EPS growth estimate → Yahoo historical → default 5%)
   - Years 6–10: half the primary rate (mean-reversion assumption)
   - Years 11–20: fixed 4% terminal growth
   - Intrinsic value = sum of discounted cash flows + terminal value, adjusted for net debt, divided by shares outstanding (all share classes — Yahoo's `impliedSharesOutstanding`, not the single-class `sharesOutstanding`)

4. **Beta-driven discount rate** — uses a CAPM-style lookup table keyed on beta, with separate tables for US and HK/China-listed stocks. Higher-beta companies are discounted more heavily.

5. **Verify panel** — after fetching, the UI surfaces key financial figures with source attribution so the user can sanity-check the auto-filled inputs before running the model.

6. **Model comparison** — under the headline value, a bar chart sets every model's value per share against the share price, so the single number is read as one of several. Two families:
   - **Discounted cash flow** — the same 20-year model on each base (operating cash flow, free cash flow, normalized FCF, net income), at the growth and discount rates in the inputs panel. Clicking a row switches the calculator to that base. For financial companies only the net income row is drawn.
   - **What the market has paid** — the company's own median P/E, P/S and P/B over the last four fiscal years, applied to today's earnings, sales and book value per share. These use no growth or discount assumption, so they are an independent check on the first family and do not move when those inputs change.

   The headline above the chart says how many models put the value above the price and gives each family's range. A bar beyond three times the price (the screener's plausibility limit) is cut off with a notched end so it cannot flatten the others. "Figures behind the chart" opens the same numbers as tables, including each fiscal year's multiple.

   The DCF engine (`computeIV`), the rows, the chart's markup and its tooltip are in `docs/shared/model-comparison.js`, with the styles in `model-comparison.css` beside it. The screener's stock page loads the same two files and draws the same chart from the nightly snapshot, so the two pages cannot drift apart. This page keeps only what is its own: `buildValuationRange()` hands the module the rates in the inputs panel, the active base with the result already on screen, and this page's reasons for a row it cannot fill ("needs live data" on the offline fallback, "reporting currency unconfirmed", "not available while an exchange rate is applied"). A click on a row is caught on the results panel and switches the base.

## Market-history multiples

Computed by `YahooFinanceFetcher.get_multiple_history()` and returned by the API as `multiples`, through `market_multiples()` in the same file. The nightly screener job calls the same function and stores the same field in each `data.json` record, which is what the stock page's chart reads.

- A fiscal year's multiple = average monthly close over that year (adjusted for splits, not dividends) ÷ that year's earnings, revenue or book value per share. The typical multiple is the **median** of the years on record, because with four data points one unusual year would drag a mean.
- Value = typical multiple × today's per-share figure: trailing twelve months for earnings and revenue, latest quarter for book value, latest fiscal year for half-yearly filers.
- A multiple needs at least three usable years (a loss year has no P/E) and a positive figure today; otherwise the row says why instead of showing a bar.
- Share counts in the statements are restated to the quoted line when they are in different units (depositary receipts; Berkshire, whose average and period-end counts are in different classes). A count that moves more than 3× across the years is treated as an unrestated split and nothing is returned.
- Not computed when the statements and the share price are in different currencies (`{"available": false, "reason": "currency"}`), because each year's multiple would carry that year's exchange rate. This page's offline fallback, `calculator_cache.json`, carries neither the multiples nor normalized FCF, so those rows read "needs live data" when the live server is offline.

Limits: Yahoo provides four fiscal years, so "typical" is a short memory, and a company whose multiple has re-rated for good reasons will look expensive or cheap against it.

## Data flow for growth

The page calls the live API first. If the ticker is in the nightly screener snapshot with a FinViz-sourced growth rate, that rate replaces the API's Yahoo estimate (`applyScreenerGrowth`). The snapshot is also the fallback when the live server is offline, and it fills in beta, discount rate, company name, sector and industry when the live API returns them empty (`fillGapsFromSnapshot`) — Yahoo sometimes withholds the company profile from the API host. A link under the growth field opens FinViz so users can enter a figure by hand.

## Currencies

Statements are in the company's reporting currency (`currency`); the share price is in the listing currency (`trading_currency`). They differ for foreign filers — TSM reports in TWD and trades in USD, Tencent reports in CNY and trades in HKD. The API returns `exchange_rate` (one unit of reporting currency in listing currency, from Yahoo's `XXXYYY=X` pair) and the page fills the Exchange Rate field with it, so the per-share value is comparable to the price. The field resets to 1 on every fetch. If the rate cannot be fetched the page shows an "Enter exchange rate" warning.

## Trailing figures: one rule for the three bases

Operating cash flow, free cash flow and net income are read by one rule, `YahooFinanceFetcher._trailing()`, through `get_trailing_bases()`, the getter the nightly screener also reads:

1. Four consecutive quarters on record: their sum
2. A quarter missing among the four latest, or fewer than four on record: Yahoo's own trailing-twelve-month figure, taken only when it is dated at the line's latest quarter or later
3. Otherwise the latest fiscal year (always, for a half-yearly filer)
4. No fiscal year either: the quarters there are, scaled to a year

The API returns, for each base, `ocf_basis` / `fcf_basis` / `ni_basis` (`"ttm"`, `"annual"` or `"annualised"`) and `ocf_period_end` / `fcf_period_end` / `ni_period_end`. The verify panel names the period beside each figure ("Oper. Cash Flow (TTM to Sep 2026)", "Net Income (fiscal year to May 2026)") and the hint under the cash flow field says which period the fetched figure covers. The wording comes from `periodLabel()` in `docs/shared/model-comparison.js`, which the screener's stock page uses too. A period that is not known is not named.

Why: on 20 December 2026 Yahoo lacked the June 2026 quarter for 39 of the 503 S&P 500 companies. Operating cash flow and net income then summed the four quarters on record, which counts a quarter of last year in place of the missing one, while free cash flow fell back to the fiscal year, so the 1.5× test compared figures for different periods. Against the companies' filings (30 of the 39 could be rebuilt) the four-quarter sum was exact for none, the fiscal year for 2, and Yahoo's trailing figure for 29. The measurement, the alternatives and what moved in the screener are in the screener's document, "Trailing figures".

## Free cash flow basis

`fcf_millions` is Yahoo's Free Cash Flow row under the rule above, or operating cash flow less capital spending when both give a trailing figure for the same period. Before December 2026 it was the only base that refused to sum across a missing quarter; it fell back to the fiscal year, which for Amazon was $7,695M against −$46,892M over the twelve months to September 2026.

## Net income basis

`ni_millions`, the Net Income base, is net income from continuing operations over the trailing twelve months, for every company. It is the figure the loss test and the 1.5× operating cash flow test already used (`ni_cont_ops_millions`, the same number under its older name) and the one the nightly screener stores as `ni_ttm_m`, so the model comparison chart's Net income row starts from the same figure here and on the screener's stock page. Both read `YahooFinanceFetcher.get_trailing_bases()`.

Until December 2026 the base was the latest fiscal year's net income for every company outside the financial sector, while operating and free cash flow beside it were trailing. A fiscal year can be nine months old: on 6 December 2026 Microsoft's row read $656 a share from $133.75B here and $700 from $142.63B on the stock page, and Nvidia's fiscal-year figure was 38% below its trailing one. One period for every row means the rows differ because the bases differ, not because their dates do. The loss test follows: a loss in the last fiscal year that has since turned to profit no longer moves the selection to free cash flow, which is the screener's rule.

How the figure is read:

- **The income statement's line** — Yahoo's "Net Income Continuous Operations", over the period the rule above gives every base. `ni_basis` says which
- **Not the cash flow statement's line of nearly the same name** — "Net Income From Continuing Operations" there is the statement's opening line, total net income, and includes a divested business and the gain on selling it. For Martin Marietta's twelve months to September 2026 it was $2,299M against $824M from continuing operations, which is the filed figure; for Kimberly-Clark $3,335M against $1,780M. Until December 2026 the base read that line. A DCF projects the business that remains, and the loss test and the 1.5× test should not be moved by a one-off gain
- **After tax, by construction** — under IFRS a cash flow statement may open with pretax profit, filed under the same name (TSMC, AstraZeneca, Sony). The old getter detected and swapped that out; the income statement's line needs no guard
- **Before minority owners' share** — the line is the whole group's profit from continuing operations. For Verizon in December 2026 it was $16.86B against $16.42B attributable to shareholders. Taking minority owners' share out would matter most for asset managers and was left as a separate decision
- **Half-yearly filers** — the latest fiscal year's net income; the verify panel then reads "Net Income (fiscal year to Dec 2025)". Annualising or summing half-years would count two years
- **A recent listing** with fewer than four quarters gets Yahoo's trailing figure, else its fiscal year; what there is is scaled to a year only when neither exists, and is labelled "annualised"

In the screener, moving to this line changed the selected base for five stocks (Honeywell Aerospace, Kimberly-Clark, Martin Marietta, Occidental and Regency Centers go to free cash flow, because net income from continuing operations is lower than the total and the 1.5× test now fires) and one rating.

Limits: Yahoo's quarters do not always add up to the filed figure after a restatement (Occidental: $4,929M from its quarters against $5,310M filed). When Yahoo throttles the quarterly statements the figure falls back to the fiscal year and the label says so. An offline snapshot written before the period fields existed names no period.

## Growth inputs

Typing a Years 1–5 rate sets Years 6–10 to half of it, until the user types their own Years 6–10 figure. A new fetch or the cap toggle restores the link.

## When Yahoo withholds the company profile

Yahoo rate-limits its company-profile endpoint (HTTP 429) for the API host's shared address, while the price and statement endpoints keep answering. The API therefore does not depend on the profile:

- **Name, exchange, trading currency** — from price-chart metadata; **sector, industry** — from Yahoo's search endpoint (`YahooFinanceFetcher.get_profile()`).
- **Beta** — computed from five years of monthly returns against the S&P 500 (`get_beta()`, returned with `beta_source: "computed"`). Close to Yahoo's figure for US stocks; can differ noticeably for foreign companies.
- **Reporting currency** — read from the currency tag on Yahoo's statements endpoint (`_statement_currency()`), which yfinance otherwise discards. Only if that also fails does the API return the trading currency with `currency_unverified: true`, and the page shows a "Reporting currency unconfirmed" warning (suppressed for S&P 500 tickers, which report in USD).
- **Analyst growth** — unavailable; falls back to historical growth (S&P 500 tickers still get FinViz via the screener snapshot).

## Key files

```
index.html                          # This page — all UI logic in vanilla JS
docs/shared/model-comparison.js     # DCF engine and model comparison chart, shared with the screener's stock page (no page code but the tooltip)
docs/shared/model-comparison.css    # The chart's styles
api_server.py                       # Flask endpoint: /api/fetch-stock/<symbol>
shared/fetchers/yahoo_finance.py    # Pulls financials, beta, share count, analyst growth, market-history multiples
tests/test_multiple_history.py      # Multiples calculation, the API field and the nightly snapshot field
tests/test_model_comparison.py      # The chart on both pages, run under Node
tests/test_dcf_consistency.py       # The Python and JavaScript DCF agree
tests/test_net_income_base.py       # The Net Income base: one trailing figure from Yahoo's statements to the row on both pages
tests/test_trailing_figures.py      # One rule for the three bases when Yahoo lacks a quarter, and the period each figure is labelled with
tests/test_reduced_motion.py        # Reduced motion: the headline figure is not counted up, and CSS motion is off
```

## UI layout

- **Search bar** — ticker input + Fetch button + Calculate button
- **Left column** — editable input fields (cash flow, growth rates, discount rate, shares, debt, cash)
- **Right column** — results: intrinsic value, model comparison chart, margin of safety, 20-year cash flow table, source data verification panel
- **Server status badge** — shows whether the live Render backend is reachable; inputs can still be entered manually if offline
- **Narrow phones** — under 375px the header drops its mark and the two top result cards stack, so nothing runs past the screen's edge at 320px

## Design choices worth noting

- All fields are editable after auto-fill — the calculator is a starting point, not a black box
- The headline value counts up to its figure. A visitor whose system asks for reduced motion gets the figure at once, with no fade-ins or transitions
- Growth rate is capped at 25% by default (toggle to "Actual" to remove the cap) to prevent model blow-up on high-growth outliers. The cap is defined once in `shared/dcf_rules.py`; the page reads it from the nightly snapshot's `model.growth_cap_pct` and the API's `growth_cap_pct`, and the hint under the field shows the source figure whenever the cap applied. The screener applies the same cap, so both tools give the same value for a ticker
- A result that is negative, more than 3× the price or under 1/3 of it gets a "Low confidence" note beside the value — the same range the screener uses to keep results out of its default ranking (`model` in the API response and the snapshot)
- A result calculated from a negative cash flow is labelled "Not a valuation" instead: it is twenty years of outflows less debt, and the screener does not rate a stock on such a base. The comparison chart draws no value on a negative base, the active row included. A value at or below zero shows "No value above zero" where the discount or premium would be, because a price cannot be at a discount to it
- When the live server is offline the page works out `base_not_rated_reason` itself from the nightly cache (`cacheEntryToApiData`); a test runs that function under Node against the Python rule for every cached ticker
- Shares the site-wide light neutral theme (`#edece7` ground, Host Grotesk, square corners, ink buttons); teal `#0d5c63` appears only in data marks, and green/red/yellow only where they carry valuation meaning
