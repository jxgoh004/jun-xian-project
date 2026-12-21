/*
 * Model comparison: every model's value per share, drawn against the share price,
 * so that a single intrinsic value is read as one of several.
 *
 * Two families of models:
 *
 *   1. Discounted cash flow. The same 20-year model on each cash flow base:
 *      operating cash flow, free cash flow, normalized FCF and net income.
 *   2. What the market has paid. The company's own median P/E, P/S and P/B over
 *      recent fiscal years, applied to today's earnings, sales and book value
 *      per share. It uses no growth or discount assumption, so it is an
 *      independent check on family 1.
 *
 * One file for both pages that draw the chart, so their rules cannot drift apart:
 *
 *   - the calculator (docs/projects/calculator/index.html) builds it from the
 *     live API's response and the figures in its inputs panel
 *   - the screener's stock page (docs/projects/screener/stock.html) builds it
 *     from the nightly snapshot record alone (`fromSnapshot`)
 *
 * `computeIV` is the JavaScript copy of `calculate_intrinsic_value` in
 * scripts/fetch_sp500.py; tests/test_dcf_consistency.py keeps the two in step.
 *
 * Everything except `wireTooltip` is a pure function with no DOM, so the tests
 * run it under Node. The styles are in model-comparison.css, beside this file.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) { module.exports = factory(); }
  else { root.ModelComparison = factory(); }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  // The cash flow bases of family 1, in the order they are drawn.
  const BASES = [
    ['ocf',  'Operating cash flow'],
    ['fcf',  'Free cash flow'],
    ['nfcf', 'Normalized FCF'],
    ['ni',   'Net income'],
  ];

  // The multiples of family 2: key, row name, ratio, what it prices, and the
  // two reasons a row can have no value.
  const MULTIPLES = [
    ['pe', 'Earnings',   'P/E', 'earnings',   'fewer than 3 profitable years on record',   'earnings are negative today'],
    ['ps', 'Sales',      'P/S', 'sales',      'fewer than 3 years of revenue on record',   'no revenue today'],
    ['pb', 'Book value', 'P/B', 'book value', 'fewer than 3 years of positive book value', 'book value is negative today'],
  ];

  // The screener's growth path after Years 1-5 (scripts/fetch_sp500.py):
  // Years 6-10 at half the Years 1-5 rate, Years 11-20 at a fixed 4%.
  const SCREENER_RATES = { years_6_10_share: 0.5, years_11_20: 0.04 };

  // Words a page may replace. The defaults are the calculator's.
  const TEXT = {
    title:       'Model comparison',
    dcfHint:     'At the growth and discount rates entered. Click a row to switch to it.',
    historyHint: 'Median multiple of recent fiscal years × today’s figure.',
    flag:        'ACTIVE',     // beside the name of the row the headline value comes from
    flagWord:    'active',     // the same, in the table of figures
    dcfNote:     '',           // under the table of figures
    historyNote: 'These three values do not move with the growth and discount rates.',
    cardClass:   '',
    cardStyle:   '',
  };

  function isNum(v) { return typeof v === 'number' && isFinite(v); }

  // ── Formatters ─────────────────────────────────────────────────────────────
  function fmt(n, dec = 2) {
    if (n === null || n === undefined || isNaN(n)) return '—';
    return n.toLocaleString('en-US', { minimumFractionDigits: dec, maximumFractionDigits: dec });
  }
  function fmtM(n) {
    if (n === null || n === undefined) return '—';
    if (Math.abs(n) >= 1000) return '$' + fmt(n / 1000, 2) + 'B';
    return '$' + fmt(n, 0) + 'M';
  }
  // A rate in percent, with a true minus sign like the money figures around it.
  function fmtRate(pct) {
    const text = fmt(Math.abs(pct), 2);
    return (pct < 0 && text !== '0.00' ? '−' : '') + text + '%';
  }
  function escHtml(s) {
    return String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  // ── DCF engine ─────────────────────────────────────────────────────────────
  // 20 years of cash flow growing at g1 (Years 1-5), g2 (6-10) and g3 (11-20),
  // discounted at r, less debt, plus cash, per share. Rates are fractions;
  // money and shares are in millions.
  function computeIV(CF, g1, g2, g3, r, debt, cash, shares, exchangeRate) {
    let prevCF = CF, prevDF = 1, totalPV = 0;
    for (let yr = 1; yr <= 20; yr++) {
      const g    = yr <= 5 ? g1 : yr <= 10 ? g2 : g3;
      const proj = prevCF * (1 + g);
      const df   = prevDF / (1 + r);
      totalPV   += proj * df;
      prevCF = proj; prevDF = df;
    }
    const ivPS = (totalPV / shares - debt / shares + cash / shares) * exchangeRate;
    return { totalPV, ivPS };
  }

  // ── Chart helpers ──────────────────────────────────────────────────────────
  // Lowest and highest of the models that produced a value, and how many of
  // them put the value above the share price.
  function rangeSummary(values, price) {
    const v = values.filter(x => typeof x === 'number' && isFinite(x) && x > 0).sort((a, b) => a - b);
    if (!v.length) return null;
    return {
      count: v.length,
      low:   v[0],
      high:  v[v.length - 1],
      above: price > 0 ? v.filter(x => x > price).length : null,
    };
  }

  // Right-hand end of the chart's axis. A value beyond `maxMultiple` × the price
  // is the case the screener flags as saying more about the inputs than the
  // stock, so its bar is cut off there instead of flattening every other bar.
  function rangeAxisMax(values, price, maxMultiple) {
    const v = values.filter(x => typeof x === 'number' && isFinite(x) && x > 0);
    const hasPrice = price > 0;
    if (!v.length && !hasPrice) return 0;
    const cap = hasPrice ? price * maxMultiple : Infinity;
    const top = Math.max(hasPrice ? price * 1.1 : 0, ...v.map(x => Math.min(x, cap)));
    return top * 1.04;
  }

  // Why the multiples were not computed at all, or '' when they were. The
  // reasons are the ones `market_multiples` (shared/fetchers/yahoo_finance.py)
  // and the nightly job (scripts/fetch_sp500.py) write.
  function unavailableWhy(multiples) {
    if (!multiples) return 'no market history on record';
    if (multiples.available === false) {
      if (multiples.reason === 'currency') return 'statements and share price are in different currencies';
      if (multiples.reason === 'not_fetched') return 'not fetched in the latest nightly run';
      return 'not enough price or statement history';
    }
    return '';
  }

  // ── The rows ───────────────────────────────────────────────────────────────
  // Seven rows, always in the same order: a row has a value, or says why not.
  //
  //   input = {
  //     price, sym, maxMultiple,
  //     dcf: {
  //       why,                  reason the whole family is withheld ('' draws it)
  //       financial,            only the net income row is drawn
  //       financialWhy,         the page's words for the other three rows
  //       bases: {ocf, fcf, nfcf, ni},        cash flow in millions; null = no figure
  //       missing: {nfcf: '…'},               the page's words for a base with no figure
  //       active,               key of the base the headline value comes from
  //       activeCashFlow, activeValue,        that row's figures, when the page has its own
  //       g1, g2, g3, r, debt, cash, shares, exchangeRate,
  //       noNetDebt,            the model ran without the debt and cash adjustment
  //       switchable,           rows can be chosen (the calculator)
  //     },
  //     history: {
  //       multiples,            the API's or the snapshot's `multiples` field
  //       why,                  the page's own reason for having none, if it has one
  //       withheld: {pe: '…'},  rows the page does not draw, with its reason
  //     },
  //   }
  //
  // Returns null when no model produced a value.
  function build(input) {
    const dcf = input.dcf || {}, history = input.history || {};
    const sym = input.sym || '$';
    const price = isNum(input.price) && input.price > 0 ? input.price : null;
    const money = v => sym + fmt(v);
    const rows = [];

    // ── Family 1: the 20-year DCF on each cash flow base ──
    const { g1, g2, g3, r, debt, cash, shares } = dcf;
    const exchangeRate = dcf.exchangeRate || 1;
    const bases = dcf.bases || {}, missing = dcf.missing || {};
    BASES.forEach(([key, name]) => {
      const active = !dcf.why && key === dcf.active;
      const cf = active && dcf.activeCashFlow !== undefined ? dcf.activeCashFlow : bases[key];
      // The page's own figure for the row its headline value comes from.
      const own = active && dcf.activeValue !== undefined;
      const row = { group: 'dcf', key, name, active, value: null, how: '', lines: [] };
      if (dcf.why) {
        row.how = dcf.why;
      } else if (!active && dcf.financial && key !== 'ni') {
        row.how = dcf.financialWhy || 'not used for banks and insurers';
      } else if (cf == null || isNaN(cf)) {
        row.how = missing[key] || 'no figure available';
      } else if (cf < 0) {
        // No base is discounted from a negative figure, the flagged one included:
        // the screener does not rate such a stock (shared/dcf_rules.py).
        row.how = `negative (−${fmtM(-cf)}), so a DCF does not apply`;
      } else {
        const value = own
          ? dcf.activeValue
          : computeIV(cf, g1, g2, g3, r, debt, cash, shares, exchangeRate).ivPS;
        const from = fmtM(cf);
        if (value > 0) {
          row.value = value;
          row.switchable = !!dcf.switchable && !active;
          row.how = `from ${from} a year`;
          row.lines = [
            `20 years of cash flow, starting from ${from}`,
            `growing ${fmtRate(g1 * 100)}, ${fmtRate(g2 * 100)}, then ${fmtRate(g3 * 100)} a year`,
            `discounted at ${fmtRate(r * 100)}, ` + (dcf.noNetDebt ? 'with no debt or cash adjustment' : 'less debt, plus cash'),
          ];
        } else {
          row.how = `from ${from} a year: below zero after debt`;
        }
      }
      rows.push(row);
    });

    // ── Family 2: what the market has typically paid ──
    const m = history.multiples;
    const historyWhy = history.why || unavailableWhy(m);
    const withheld = history.withheld || {};
    MULTIPLES.forEach(([key, name, ratio, noun, fewYears, notPositive]) => {
      const row = { group: 'history', key, name, ratio, value: null, how: historyWhy, lines: [] };
      const x = !historyWhy && !withheld[key] && m[key];
      if (!historyWhy && withheld[key]) {
        row.how = withheld[key];
        row.withheld = true;
      } else if (x && x.value == null) {
        row.how = x.reason === 'not_positive_now' ? notPositive : fewYears;
      } else if (x) {
        const basis = { ttm: 'trailing 12 months', mrq: 'latest quarter', annual: 'latest fiscal year' }[x.now_basis];
        row.value = x.value;
        row.how = `${fmt(x.typical, 1)}× × ${money(x.per_share_now)} a share`;
        row.lines = [
          `Median ${ratio} of ${x.years_used} fiscal years: ${fmt(x.typical, 1)}×`,
          m.periods.map((p, i) => `${p} ${x.by_period[i] != null ? fmt(x.by_period[i], 1) + '×' : '—'}`).join(' · '),
          `× ${noun} of ${money(x.per_share_now)} a share${basis ? ' (' + basis + ')' : ''}`,
        ];
      } else if (!historyWhy) {
        row.how = 'no figure available';
      }
      rows.push(row);
    });

    const values  = rows.map(x => x.value);
    const summary = rangeSummary(values, price);
    if (!summary) return null;
    const axisMax = rangeAxisMax(values, price, input.maxMultiple || 3);
    const at      = price != null ? price / axisMax : 0;

    rows.forEach(x => {
      x.figure = x.value != null ? money(x.value) : '—';
      x.gap = x.gapClass = '';
      if (x.value != null && price != null) {
        const gap = price / x.value - 1;
        x.gap      = gap < 0 ? `price ${fmt(-gap * 100, 1)}% below` : `price ${fmt(gap * 100, 1)}% above`;
        x.gapClass = gap < 0 ? 'below' : 'above';
      }
    });

    return { rows, summary, axisMax, at, price, sym, multiples: historyWhy ? null : m };
  }

  // ── The chart ──────────────────────────────────────────────────────────────
  // The comparison as HTML: a headline, the two groups of rows against one
  // price line, and the same figures as tables. `text` replaces any of TEXT.
  function render(model, text) {
    const o = Object.assign({}, TEXT, text);
    const { rows, summary, axisMax, at, price, sym } = model;
    const m = model.multiples;
    const money = v => sym + fmt(v);

    const rowHtml = x => {
      const i   = rows.indexOf(x);
      const tag = x.switchable ? 'button' : 'div';
      const use = x.switchable ? `type="button" data-switch="${x.key}"` : 'tabindex="0"';
      const cls = ['range-row', x.active ? 'active' : '', x.value == null ? 'none' : ''].filter(Boolean).join(' ');
      const bar = x.value == null ? '' :
        `<span class="range-bar${x.value > axisMax ? ' clipped' : ''}" style="width:${Math.min(x.value / axisMax, 1) * 100}%"></span>`;
      return `<${tag} class="${cls}" data-range-row="${i}" ${use}>
      <span class="range-label">
        <span class="range-name">${x.name}${x.active ? ` <span class="range-flag">${escHtml(o.flag)}</span>` : ''}</span>
        <span class="range-how">${escHtml(x.how)}</span>
      </span>
      <span class="range-track">${bar}</span>
      <span class="range-figure"><span class="v">${x.figure}</span>${x.gap ? `<span class="d ${x.gapClass}">${x.gap}</span>` : ''}</span>
    </${tag}>`;
    };
    const headHtml = (title, how, first) => `<div class="range-row head">
      <span class="range-label"><span class="range-group">${title}</span><span class="range-how">${escHtml(how)}</span></span>
      <span class="range-track">${first && price != null ? `<span class="range-price-label${at > 0.6 ? ' flip' : ''}">Price ${money(price)}</span>` : ''}</span>
      <span class="range-figure">${first ? '<span class="range-group">Value per share</span>' : ''}</span>
    </div>`;

    const dcfRows = rows.filter(x => x.group === 'dcf');
    const histRows = rows.filter(x => x.group === 'history');

    // Headline: where the price sits, then each family's range. The cash flow
    // models share their assumptions, so one median across all seven would
    // mostly restate them; the two ranges show whether the two views agree.
    const n = summary.count;
    const models = `${n} model${n === 1 ? '' : 's'}`;
    const where = price == null ? `<strong>${models}</strong>`
      : summary.above === n ? `Price <strong>${money(price)}</strong> is below ${n === 1 ? 'the one model' : `all <strong>${models}</strong>`}`
      : summary.above === 0 ? `Price <strong>${money(price)}</strong> is above ${n === 1 ? 'the one model' : `all <strong>${models}</strong>`}`
      : `Price <strong>${money(price)}</strong> is below <strong>${summary.above} of ${models}</strong>`;
    const round = v => sym + fmt(v, v >= 100 ? 0 : 2);
    const familyRange = (label, group) => {
      const s = rangeSummary(group.map(x => x.value), price);
      if (!s) return '';
      return ` · ${label} ${s.count === 1 ? round(s.low) : `${round(s.low)} to ${round(s.high)}`}`;
    };
    const spread = familyRange('cash flow', dcfRows) + familyRange('market history', histRows);
    const tableRow = x => `<tr><td>${x.name}${x.active ? ` (${escHtml(o.flagWord)})` : ''}</td><td style="text-align:left;">${escHtml(x.how)}</td><td>${x.figure}</td><td>${x.gap || '—'}</td></tr>`;
    const historyTable = histRows.some(x => x.value != null) ? `
      <div class="table-wrap"><table>
        <thead><tr><th style="text-align:left;">Multiple by fiscal year</th>${m.periods.map(p => `<th>${escHtml(p)}</th>`).join('')}<th>Median</th></tr></thead>
        <tbody>${histRows.filter(x => m[x.key] && !x.withheld).map(x => `<tr><td>${x.ratio}</td>${
          m[x.key].by_period.map(v => `<td>${v != null ? fmt(v, 1) + '×' : '—'}</td>`).join('')
        }<td>${m[x.key].typical != null ? fmt(m[x.key].typical, 1) + '×' : '—'}</td></tr>`).join('')}</tbody>
      </table></div>
      <p class="range-note">A fiscal year's multiple is the average monthly closing price over that year divided by that year's earnings, sales or book value per share. The median of the years on record is applied to today's figure. ${escHtml(o.historyNote)}</p>` : '';
    const dcfNote = o.dcfNote ? `
      <p class="range-note">${escHtml(o.dcfNote)}</p>` : '';

    return `
    <div class="range-card${o.cardClass ? ' ' + escHtml(o.cardClass) : ''}"${o.cardStyle ? ` style="${escHtml(o.cardStyle)}"` : ''}>
      <div class="range-head">
        <span class="range-title">${escHtml(o.title)}</span>
        <span class="range-summary">${where}${spread}</span>
      </div>
      <div class="range-chart${price != null ? ' has-price' : ''}" style="--at:${at.toFixed(4)};">
        ${headHtml('Discounted cash flow', o.dcfHint, true)}
        ${dcfRows.map(rowHtml).join('')}
        ${headHtml('What the market has paid', o.historyHint, false)}
        ${histRows.map(rowHtml).join('')}
      </div>
      <details class="range-details">
        <summary>Figures behind the chart</summary>
        <div class="table-wrap"><table>
          <thead><tr><th style="text-align:left;">Model</th><th style="text-align:left;">Built from</th><th>Value per share</th><th>Price against value</th></tr></thead>
          <tbody>${rows.map(tableRow).join('')}</tbody>
        </table></div>${dcfNote}${historyTable}
      </details>
    </div>`;
  }

  // ── From a nightly snapshot record ─────────────────────────────────────────
  // The comparison for one record of the screener's data.json, under the
  // screener's own rules (shared/dcf_rules.py, scripts/fetch_sp500.py):
  //
  //   - the growth rate the screener applied (capped), then half of it, then 4%,
  //     at the discount rate set by the stock's beta
  //   - a financial company is valued on net income alone, with no debt or
  //     cash adjustment
  //   - a stock the screener does not value on cash flow (a REIT) gets no cash
  //     flow rows at all. The sales and book value rows use no cash flow, so
  //     they stay; the earnings row goes, because a REIT's reported earnings
  //     are after property depreciation and swing with property sales, which
  //     is the reason the screener asks for funds from operations instead
  //   - a record written before the snapshot carried normalized FCF or the
  //     multiples says so, instead of leaving a gap
  //
  // `rules` is the snapshot's `model` block. Returns the input for `build`.
  function fromSnapshot(stock, rules) {
    const financial = stock.basis === 'earnings';
    const reit = stock.basis === 'not_rated' && stock.rating_reason === 'reit';
    const g1 = stock.growth_applied_pct, r = stock.discount_rate_pct;
    const shares = stock.shares_outstanding_m;
    const notYet = 'not in the nightly snapshot yet';

    let why = '';
    if (stock.basis === 'not_rated') {
      why = reit ? 'not used for REITs' : 'not used for this kind of company';
    } else if (!isNum(g1) || !isNum(r) || !(shares > 0)) {
      why = 'not enough data to run the model';
    }

    const dcf = {
      why,
      financial,
      // The screener puts the whole Financial Services sector on net income,
      // payment networks and exchanges included, so "banks and insurers" would
      // be wrong on some of these pages.
      financialWhy: 'not used for financial companies',
      bases: { ocf: stock.ocf_m, fcf: stock.fcf_m, nfcf: stock.normalized_fcf_m, ni: stock.ni_ttm_m },
      missing: stock.normalized_fcf_m === undefined ? { nfcf: notYet } : {},
      active: BASES.some(([key]) => key === stock.method) ? stock.method : null,
      g1: g1 / 100,
      g2: g1 / 100 * SCREENER_RATES.years_6_10_share,
      g3: SCREENER_RATES.years_11_20,
      r: r / 100,
      debt: financial ? 0 : (stock.debt_m || 0),
      cash: financial ? 0 : (stock.cash_m || 0),
      shares,
      exchangeRate: 1,
      noNetDebt: financial,
    };
    // The flagged row shows the snapshot's own figure, so it cannot differ from
    // the page's headline value by a rounded cent.
    if (isNum(stock.intrinsic_value)) dcf.activeValue = stock.intrinsic_value;

    return {
      price: stock.current_price,
      sym: '$',
      maxMultiple: (rules && rules.plausible_max_price_multiple) || 3,
      dcf,
      history: {
        multiples: stock.multiples,
        why: stock.multiples === undefined ? notYet : '',
        withheld: reit ? { pe: 'not used for REITs: depreciation distorts their earnings' } : {},
      },
    };
  }

  // The period a base covers, in words: "TTM to Sep 2026", "fiscal year to
  // Dec 2025". `basis` and `periodEnd` are a base's *_basis and *_period_end
  // from the live API or the nightly snapshot (YahooFinanceFetcher._trailing
  // gives all three bases by one rule). Empty when the basis is unknown, as in
  // a snapshot written before the fields existed: the pages then name no
  // period instead of assuming one.
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  function periodLabel(basis, periodEnd) {
    const date = /^(\d{4})-(\d{2})-\d{2}/.exec(periodEnd || '');
    const month = date && MONTHS[Number(date[2]) - 1];
    const end = month ? `${month} ${date[1]}` : '';
    if (basis === 'ttm') return end ? `TTM to ${end}` : 'TTM';
    if (basis === 'annual') return end ? `fiscal year to ${end}` : 'last fiscal year';
    if (basis === 'annualised') return end ? `annualised, to ${end}` : 'annualised';
    return '';
  }

  // A figure's name with its period: "Net Income (TTM to Sep 2026)", or the
  // bare name when the period is unknown.
  function withPeriod(name, basis, periodEnd) {
    const period = periodLabel(basis, periodEnd);
    return period ? `${name} (${period})` : name;
  }

  // The words around a snapshot record's chart: the rates the cash flow rows
  // were run at, and how the row behind the page's headline value is marked.
  function snapshotText(stock) {
    const g1 = stock.growth_applied_pct, r = stock.discount_rate_pct;
    const pct = fmtRate;
    let dcfHint, dcfNote = '';
    if (stock.basis === 'not_rated') {
      dcfHint = stock.rating_reason === 'reit'
        ? 'Not run for a REIT, which is judged on funds from operations.'
        : 'Not run: the screener does not value this kind of company on cash flow.';
    } else if (!isNum(g1) || !isNum(r)) {
      dcfHint = 'Not run: the screener has no growth or discount rate for this stock.';
    } else {
      dcfHint = `Growth ${pct(g1)}${stock.growth_capped ? ' (capped)' : ''}, `
        + `${pct(g1 * SCREENER_RATES.years_6_10_share)}, then ${pct(SCREENER_RATES.years_11_20 * 100)} a year; `
        + `discounted at ${pct(r)}.`;
      dcfNote = 'Each cash flow model runs 20 years at the screener’s rates: Years 1–5 at its growth rate for the stock, '
        + 'Years 6–10 at half of that, Years 11–20 at 4%, discounted at the rate set by the stock’s beta. '
        + (stock.basis === 'earnings'
          ? 'A financial company is valued on net income, with no debt or cash adjustment. '
          : 'Debt is subtracted and cash added. Normalized FCF is operating cash flow less the average capital '
            + 'spending of the periods on record, which smooths a one-off investment surge. ')
        + (isNum(stock.intrinsic_value)
          ? 'The row marked as the basis is the one behind the intrinsic value above.'
          : 'The row marked as the basis is the one the screener selects. It cannot be discounted here, so the stock has no intrinsic value.');
    }
    return {
      dcfHint,
      flag: 'BASIS',
      flagWord: 'screener’s basis',
      dcfNote,
      historyNote: 'These three values use no growth or discount rate.',
    };
  }

  // ── Tooltip (the only part that needs a page) ──────────────────────────────
  // One tooltip for the comparison rows inside `panel`: the same details on
  // hover and on keyboard focus. `getRows` returns the rows now on screen.
  function wireTooltip(panel, getRows) {
    const tip = document.createElement('div');
    tip.className = 'range-tip';
    tip.setAttribute('role', 'tooltip');
    tip.hidden = true;
    document.body.appendChild(tip);

    function fill(row) {
      const x = (getRows() || [])[+row.dataset.rangeRow];
      if (!x) return false;
      const line = (cls, text) => { const el = document.createElement('div'); el.className = cls; el.textContent = text; return el; };
      tip.replaceChildren(
        line('range-tip-value', x.figure + (x.gap ? '  ·  ' + x.gap : '')),
        line('range-tip-name', x.name + (x.group === 'dcf' ? ' · 20-year DCF' : ' · market history')),
        ...(x.lines.length ? x.lines : [x.how]).map(t => line('range-tip-line', t)),
      );
      return true;
    }
    function place(x, y) {
      tip.hidden = false;
      const w = tip.offsetWidth, h = tip.offsetHeight;
      tip.style.left = Math.max(8, Math.min(x + 14, window.innerWidth - w - 8)) + 'px';
      tip.style.top  = (y + 18 + h > window.innerHeight ? Math.max(8, y - h - 12) : y + 18) + 'px';
    }
    const hide = () => { tip.hidden = true; };

    panel.addEventListener('pointermove', e => {
      const row = e.target.closest('[data-range-row]');
      if (row && e.pointerType !== 'touch' && fill(row)) place(e.clientX, e.clientY); else hide();
    });
    panel.addEventListener('pointerleave', hide);
    panel.addEventListener('focusin', e => {
      const row = e.target.closest('[data-range-row]');
      if (!row || !row.matches(':focus-visible') || !fill(row)) return hide();
      const box = row.querySelector('.range-track').getBoundingClientRect();
      place(box.left, box.bottom - 18);
    });
    panel.addEventListener('focusout', hide);
    window.addEventListener('scroll', hide, { passive: true });
  }

  return {
    BASES, MULTIPLES, SCREENER_RATES, TEXT,
    computeIV, rangeSummary, rangeAxisMax, unavailableWhy,
    build, render, fromSnapshot, snapshotText, wireTooltip,
    periodLabel, withPeriod,
  };
}));
