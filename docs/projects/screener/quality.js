/*
 * Business quality scores for one screener record (data.json).
 *
 * Six pillars, each scored 0-10 from named parts, so a reader can see what a
 * score rests on:
 *
 *   Predictability      how close together the best and worst year of growth were,
 *                       for revenue, operating income and operating cash flow
 *   Profitability       returns on capital and margins
 *   Growth              what analysts expect and what revenue has done
 *   Economic moat       the moat analyzer's score
 *   Financial strength  debt against cash flow, and whether the business funds itself
 *   Valuation           the share price against the screener's intrinsic value
 *
 * Each part is mapped onto 0-10 by a band in RULES: linear between the value
 * that scores 0 and the value that scores 10. A pillar is the plain average of
 * its parts. The bands are round numbers. Where a measure has a natural anchor
 * the band uses it (no net debt scores 10; a price half of intrinsic value
 * scores 10). The rest are set against the spread of the S&P 500 in December
 * 2026: the predictability bands so that a third of the index reads High, a
 * third Medium and a third Low, the others so the middle company lands near
 * the middle of the scale.
 *
 * Predictability is measured on growth rates, not on margins in percentage
 * points: a one-point swing is a third of a grocer's margin and a fortieth of a
 * software company's, so points would flatter thin-margin businesses.
 *
 * Yahoo provides four fiscal years, so "best and worst year" means among those
 * years, not over a business cycle.
 *
 * Pure functions with no DOM: loaded by stock.html and by the screener table
 * in index.html (global `Quality`), and by the tests under Node.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) { module.exports = factory(); }
  else { root.Quality = factory(); }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var RULES = {
    // A pillar or part at or above these reads High or Medium; below, Low.
    rank: { high: 7, medium: 4 },
    // `zero` scores 0, `full` scores 10. Where zero is the larger number, smaller is better.
    bands: {
      // Predictability: gap between the best and worst fiscal year's growth, in percentage points
      revenue_growth_spread_pp:          { full: 2, zero: 25 },
      operating_income_growth_spread_pp: { full: 5, zero: 60 },
      cash_flow_growth_spread_pp:        { full: 10, zero: 90 },
      net_income_growth_spread_pp:       { full: 10, zero: 120 },
      // Profitability, %
      roic_pct:                          { zero: 0, full: 20 },
      roe_pct:                           { zero: 0, full: 25 },
      operating_margin_pct:              { zero: 0, full: 30 },
      fcf_margin_pct:                    { zero: 0, full: 25 },
      net_margin_pct:                    { zero: 0, full: 25 },
      // Growth, % a year
      expected_growth_pct:               { zero: 0, full: 20 },
      revenue_cagr_pct:                  { zero: 0, full: 12 },
      // Financial strength
      net_debt_to_cash_flow_years:       { full: 0, zero: 5 },
      positive_fcf_share:                { zero: 0.5, full: 1 },
      // Valuation: discount to intrinsic value, % (positive = price below value)
      discount_pct:                      { zero: -50, full: 50 }
    },
    // Fewest fiscal years a steadiness measure may rest on.
    min_years: 3,
    // Approximate return on invested capital, defined as in economic-moat/moat_scoring.py.
    tax_rate: 0.21,
    min_invested_share: 0.5
  };

  var PILLARS = ['predictability', 'profitability', 'growth', 'moat', 'strength', 'valuation'];

  function isNum(v) { return typeof v === 'number' && isFinite(v); }
  function round1(v) { return Math.round(v * 10) / 10; }
  function known(values) { return values.filter(isNum); }

  function band(value, name) {
    var b = RULES.bands[name];
    if (!isNum(value)) return null;
    var t = (value - b.zero) / (b.full - b.zero);
    return round1(Math.max(0, Math.min(1, t)) * 10);
  }

  function rank(score) {
    if (score == null) return null;
    return score >= RULES.rank.high ? 'High' : score >= RULES.rank.medium ? 'Medium' : 'Low';
  }

  function isFinancial(stock) {
    return stock.basis === 'earnings' || stock.sector === 'Financial Services';
  }

  // One trend line. Fiscal years only, oldest first, unless `withTtm`.
  function series(stock, name, withTtm) {
    var t = stock.trends || {}, years = t.years || [], values = t[name] || [], out = [];
    for (var i = 0; i < years.length; i++) {
      if (withTtm || years[i] !== 'TTM') out.push(isNum(values[i]) ? values[i] : null);
    }
    return out;
  }

  function lastKnown(values) {
    for (var i = values.length - 1; i >= 0; i--) { if (isNum(values[i])) return values[i]; }
    return null;
  }

  // Percentage of a revenue line, year by year.
  function margins(numerators, revenues) {
    return numerators.map(function (n, i) {
      var r = revenues[i];
      return isNum(n) && isNum(r) && r > 0 ? 100 * n / r : null;
    });
  }

  // Year-over-year change, %, between consecutive fiscal years.
  function growthRates(values) {
    var out = [];
    for (var i = 1; i < values.length; i++) {
      var a = values[i - 1], b = values[i];
      out.push(isNum(a) && isNum(b) && a > 0 ? 100 * (b / a - 1) : null);
    }
    return out;
  }

  function lowHigh(values, fewest) {
    var k = known(values);
    if (k.length < fewest) return null;
    var lo = Math.min.apply(null, k), hi = Math.max.apply(null, k);
    return { lo: lo, hi: hi, spread: hi - lo };
  }

  function fmtPct(v, signed) {
    var s = Math.abs(v).toFixed(1) + '%';
    if (s === '0.0%') return s;                       // never "−0.0%"
    return v < 0 ? '−' + s : (signed ? '+' + s : s);
  }

  function part(label, text, score) { return { label: label, text: text, score: score }; }

  function pillar(key, label, parts, note) {
    var scored = parts.filter(function (p) { return p.score != null; });
    var total = scored.reduce(function (sum, p) { return sum + p.score; }, 0);
    var score = scored.length ? round1(total / scored.length) : null;
    return { key: key, label: label, score: score, rank: rank(score), parts: parts, note: note || '' };
  }

  // ── Predictability ─────────────────────────────────────────────────────────

  // How far apart a line's best and worst year of growth were. A year at or
  // below zero scores 0: growth measured from a loss is not a readable figure,
  // and a line that changes sign is the opposite of predictable.
  function steadyGrowth(label, values, bandName, belowZero) {
    var k = known(values);
    if (k.length < RULES.min_years) return part(label, 'not enough fiscal years on record', null);
    var bad = k.filter(function (v) { return v <= 0; }).length;
    if (bad) return part(label, belowZero + ' in ' + bad + ' of ' + k.length + ' years', 0);
    var range = lowHigh(growthRates(values), RULES.min_years - 1);
    if (!range) return part(label, 'not enough fiscal years on record', null);
    return part(label, 'between ' + fmtPct(range.lo, true) + ' and ' + fmtPct(range.hi, true) + ' a year',
                band(range.spread, bandName));
  }

  function predictability(stock) {
    var parts = [steadyGrowth('Revenue growth', series(stock, 'revenue'), 'revenue_growth_spread_pp', 'not positive')];
    if (isFinancial(stock)) {
      parts.push(steadyGrowth('Net income growth', series(stock, 'net_income'), 'net_income_growth_spread_pp', 'a loss'));
    } else {
      parts.push(steadyGrowth('Operating income growth', series(stock, 'operating_income'),
                              'operating_income_growth_spread_pp', 'a loss'));
      parts.push(steadyGrowth('Operating cash flow growth', series(stock, 'operating_cash_flow'),
                              'cash_flow_growth_spread_pp', 'negative'));
    }
    return pillar('predictability', 'Predictability', parts,
      'Scored on the gap between the best and worst year: the narrower the gap, the more predictable.');
  }

  // ── Profitability ──────────────────────────────────────────────────────────

  // Latest fiscal year's operating income after tax, over equity plus debt less
  // cash. Cash can remove at most half of equity plus debt, so a cash-heavy
  // balance sheet cannot push the return towards infinity.
  function roicPct(stock) {
    var bvps = stock.book_value_per_share, shares = stock.shares_outstanding_m;
    var operating = lastKnown(series(stock, 'operating_income'));
    if (!isNum(bvps) || !isNum(shares) || !shares || operating == null) return null;
    var gross = bvps * shares + (stock.debt_m || 0);
    var invested = Math.max(gross - (stock.cash_m || 0), RULES.min_invested_share * gross);
    return invested > 0 ? 100 * operating * (1 - RULES.tax_rate) / invested : null;
  }

  function measured(label, value, bandName) {
    return value == null ? part(label, 'not available', null) : part(label, fmtPct(value), band(value, bandName));
  }

  function profitability(stock) {
    // Return on equity means nothing when buybacks have taken equity to zero or below.
    var bookValue = stock.book_value_per_share;
    var roePart = isNum(bookValue) && bookValue <= 0
      ? part('Return on equity', 'not meaningful: equity is ' + (bookValue < 0 ? 'negative' : 'zero'), null)
      : measured('Return on equity', isNum(stock.return_on_equity) ? 100 * stock.return_on_equity : null, 'roe_pct');
    var revenueNow = stock.revenue_ttm_m;
    var ofRevenue = function (v) { return isNum(v) && isNum(revenueNow) && revenueNow > 0 ? 100 * v / revenueNow : null; };

    if (isFinancial(stock)) {
      return pillar('profitability', 'Profitability', [
        roePart,
        measured('Net margin', ofRevenue(stock.ni_ttm_m), 'net_margin_pct')
      ]);
    }
    var operatingMargin = lastKnown(margins(series(stock, 'operating_income', true), series(stock, 'revenue', true)));
    return pillar('profitability', 'Profitability', [
      measured('Return on invested capital', roicPct(stock), 'roic_pct'),
      roePart,
      measured('Operating margin', operatingMargin, 'operating_margin_pct'),
      measured('Free cash flow margin', ofRevenue(stock.fcf_m), 'fcf_margin_pct')
    ]);
  }

  // ── Growth ─────────────────────────────────────────────────────────────────

  function revenueCagr(stock) {
    var revenue = series(stock, 'revenue'), first = -1, last = -1;
    for (var i = 0; i < revenue.length; i++) {
      if (isNum(revenue[i]) && revenue[i] > 0) { if (first < 0) first = i; last = i; }
    }
    if (first < 0 || last === first) return null;
    return { years: last - first, pct: 100 * (Math.pow(revenue[last] / revenue[first], 1 / (last - first)) - 1) };
  }

  function growth(stock) {
    var expected = isNum(stock.growth_1_5_pct) ? stock.growth_1_5_pct : null;
    var cagr = revenueCagr(stock);
    return pillar('growth', 'Growth', [
      expected == null
        ? part('Expected earnings growth', 'no estimate', null)
        : part('Expected earnings growth', fmtPct(expected, true) + ' a year', band(expected, 'expected_growth_pct')),
      cagr == null
        ? part('Revenue growth to date', 'not enough history', null)
        : part('Revenue growth, last ' + cagr.years + (cagr.years === 1 ? ' year' : ' years'),
               fmtPct(cagr.pct, true) + ' a year', band(cagr.pct, 'revenue_cagr_pct'))
    ]);
  }

  // ── Economic moat ──────────────────────────────────────────────────────────

  function moat(stock) {
    var score = isNum(stock.moat_score) ? round1(Math.max(0, Math.min(10, stock.moat_score))) : null;
    return {
      key: 'moat', label: 'Economic Moat', score: score, rank: score == null ? null : (stock.moat || null), parts: [],
      note: score == null
        ? 'No moat analysis for this company yet.'
        : 'From the moat analysis: its two strongest sources, less the bear case, capped by the financial evidence.'
    };
  }

  // ── Financial strength ─────────────────────────────────────────────────────

  function strength(stock) {
    if (isFinancial(stock)) {
      return pillar('strength', 'Financial Strength', [],
        'Not scored for the financial sector. For a bank or insurer debt is raw material, and judging it needs capital ratios this data does not include.');
    }
    var parts = [];
    var debt = stock.debt_m, cash = stock.cash_m || 0, cashFlow = stock.ocf_m;
    if (!isNum(debt)) {
      parts.push(part('Net debt', 'not available', null));
    } else if (debt - cash <= 0) {
      parts.push(part('Net debt', 'none: cash exceeds debt', 10));
    } else if (!isNum(cashFlow)) {
      parts.push(part('Net debt', 'not available', null));
    } else if (cashFlow <= 0) {
      parts.push(part('Net debt', 'no operating cash flow to repay it', 0));
    } else {
      var years = (debt - cash) / cashFlow;
      parts.push(part('Net debt', years.toFixed(1) + (years.toFixed(1) === '1.0' ? ' year' : ' years') + ' of operating cash flow',
                      band(years, 'net_debt_to_cash_flow_years')));
    }
    var fcf = known(series(stock, 'free_cash_flow'));
    if (fcf.length < RULES.min_years) {
      parts.push(part('Free cash flow', 'not enough fiscal years on record', null));
    } else {
      var positive = fcf.filter(function (v) { return v > 0; }).length;
      parts.push(part('Free cash flow', 'positive in ' + positive + ' of ' + fcf.length + ' years',
                      band(positive / fcf.length, 'positive_fcf_share')));
    }
    return pillar('strength', 'Financial Strength', parts);
  }

  // ── Valuation ──────────────────────────────────────────────────────────────

  function valuation(stock) {
    // Older snapshots carry no rating: treat a positive value as rated, as the page does.
    var rating = stock.rating || (isNum(stock.intrinsic_value) && stock.intrinsic_value > 0 ? 'rated' : 'not_rated');
    if (rating !== 'rated' || !isNum(stock.discount_pct)) {
      return pillar('valuation', 'Valuation', [], rating === 'low_confidence'
        ? 'Not scored: the valuation is flagged low confidence.'
        : 'Not scored: the screener does not rate this stock.');
    }
    var d = stock.discount_pct;
    var out = pillar('valuation', 'Valuation', [
      part('Price against intrinsic value', fmtPct(Math.abs(d)) + (d >= 0 ? ' below' : ' above'), band(d, 'discount_pct'))
    ]);
    out.rank = stock.valuation_label || out.rank;
    return out;
  }

  // All six pillars for one screener record, in the order the radar draws them.
  function score(stock) {
    var pillars = [predictability(stock), profitability(stock), growth(stock), moat(stock), strength(stock), valuation(stock)];
    return { pillars: pillars, scores: pillars.map(function (p) { return p.score; }) };
  }

  // The bands in words, for the page's "how the scores are built" table.
  var BAND_NOTES = [
    ['revenue_growth_spread_pp',          'Predictability',     'Revenue growth: gap between its best and worst year', ' pts'],
    ['operating_income_growth_spread_pp', 'Predictability',     'Operating income growth: gap between its best and worst year', ' pts'],
    ['cash_flow_growth_spread_pp',        'Predictability',     'Operating cash flow growth: gap between its best and worst year', ' pts'],
    ['net_income_growth_spread_pp',       'Predictability',     'Net income growth, for the financial sector: gap between its best and worst year', ' pts'],
    ['roic_pct',                          'Profitability',      'Return on invested capital, latest fiscal year', '%'],
    ['roe_pct',                           'Profitability',      'Return on equity, latest twelve months', '%'],
    ['operating_margin_pct',              'Profitability',      'Operating margin, latest twelve months', '%'],
    ['fcf_margin_pct',                    'Profitability',      'Free cash flow margin, latest twelve months', '%'],
    ['net_margin_pct',                    'Profitability',      'Net margin, latest twelve months, for the financial sector', '%'],
    ['expected_growth_pct',               'Growth',             'Expected earnings growth a year', '%'],
    ['revenue_cagr_pct',                  'Growth',             'Revenue growth a year over the fiscal years on record', '%'],
    ['net_debt_to_cash_flow_years',       'Financial Strength', 'Net debt, in years of operating cash flow', ' years'],
    ['positive_fcf_share',                'Financial Strength', 'Fiscal years with positive free cash flow', '%'],
    ['discount_pct',                      'Valuation',          'Share price against intrinsic value', '%']
  ];

  function describeRules() {
    return BAND_NOTES.map(function (n) {
      var name = n[0], b = RULES.bands[name], higherIsBetter = b.full > b.zero;
      var show = function (v, orLess) { return v + n[3] + (orLess ? ' or less' : ' or more'); };
      var zero = show(b.zero, higherIsBetter), full = show(b.full, !higherIsBetter);
      if (name === 'positive_fcf_share') {
        zero = Math.round(b.zero * 100) + '% of them or fewer';
        full = b.full === 1 ? 'every year' : Math.round(b.full * 100) + '% of them or more';
      } else if (name === 'net_debt_to_cash_flow_years' && b.full === 0) {
        full = 'none: cash exceeds debt';
      } else if (name === 'discount_pct') {
        zero = Math.abs(b.zero) + '% above it or more';
        full = b.full + '% below it or more';
      }
      return { pillar: n[1], part: n[2], zero: zero, full: full };
    });
  }

  return { RULES: RULES, PILLARS: PILLARS, score: score, band: band, rank: rank, roicPct: roicPct, describeRules: describeRules };
}));
