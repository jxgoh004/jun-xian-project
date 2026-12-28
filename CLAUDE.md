# Jun Xian's Portfolio — AI × Finance

This repository is Jun Xian's personal portfolio. Its purpose is to demonstrate how domain expertise in finance can be paired with AI to build tools that are actually useful — not demos, but things a value investor would open on a real research day.

The primary audience is **people evaluating Jun Xian**: recruiters, collaborators, or anyone who wants to understand how he thinks. Every decision — what to build, how to structure it, what to automate — should serve that goal.

## The through-line

Jun Xian's interest is in identifying manual, judgment-heavy processes where AI can meaningfully reduce friction or surface insight that would otherwise require hours of work. The projects here share a common idea: **investment research is a domain where a lot of the groundwork is tedious and repeatable, and AI should handle that so the human can focus on the judgment call at the end.**

Each project encodes real finance domain knowledge — not just "call an API and display the result", but deliberate choices about methodology, data sourcing, and what the output should actually mean.

## Projects

### 1. Interactive DCF Calculator (`docs/projects/calculator/`)
Computes intrinsic value per share for any stock using a 20-year multi-phase DCF model. Live financial data is fetched and all inputs are auto-filled — the user can review and adjust before running the model. Demonstrates: finance domain encoding, data pipeline design, interactive UX.
→ See `docs/projects/calculator/CLAUDE.md` for full detail.

### 2. AI Economic Moat Analyzer (`docs/projects/moat/`)
Evaluates a company's competitive durability across 5 dimensions (Brand Loyalty, Barriers to Entry, Switching Costs, Network Effects, Economies of Scale) using parallel AI agents with live web search. A synthesizer agent combines the results into a verdict and narrative. Demonstrates: multi-agent orchestration, prompt engineering, parallel async execution, structured output.
→ See `docs/projects/moat/CLAUDE.md` for full detail.

### 3. S&P 500 DCF Screener (`docs/projects/screener/`)
Runs the same DCF model as the calculator across all ~500 S&P 500 companies via a batch pipeline, and presents results as a filterable, sortable table. The table can swap its valuation columns for six quality scores and filter on them. Clicking a row opens a per-stock overview with a spider chart, financial snapshot, and embedded price chart. Demonstrates: batch pipeline design, static-site data architecture, data visualisation.
→ See `docs/projects/screener/CLAUDE.md` for full detail.

### 4. Options Skew Map (external repo: `jxgoh004/skew-map`)
Maps 25-delta put-versus-call implied-volatility skew against 1-month return for ~140 large caps and sorts each name into four verdicts (contrarian bid, chase, hedged rally, fear). Refreshed every weekday by its own GitHub Actions workflow using free Cboe and Yahoo data. Demonstrates: options-market domain encoding, data-quality guards, static-site data architecture.
→ Code, data and docs live in https://github.com/jxgoh004/skew-map (published at https://jxgoh004.github.io/skew-map/).

### Adding future projects (hub and spoke)
New projects live in their own repositories with their own GitHub Pages site. This repo is the hub: to list one, add a card in `docs/index.html` and one entry with the project's full URL in the `projects` map in the same file. Nothing else from the project is copied here.

## Tech stack

| Layer | Stack |
|-------|-------|
| Backend | Python 3 · Flask 3.1.3 · Flask-CORS · Gunicorn |
| Data | yfinance (Yahoo Finance) · FinViz (screener only; BeautifulSoup scraper) |
| AI | OpenAI Responses API · `web_search` tool · `gpt-5.4-nano` agents · `gpt-6.1-terra` synthesizer |
| Frontend | Vanilla HTML/CSS/JS · landing page and screener in Jost with one flat colour per project (three.js scenes on the landing page); calculator, scanner and moat pages still on the older light neutral theme (Host Grotesk, teal in data imagery) |
| Deployment | Render (live backend) · GitHub Pages (static portfolio) |

## Repository layout

```
api_server.py                  # Flask API — live backend for the calculator

shared/                        # cross-project code (imported by multiple projects)
  dcf_rules.py                 # Model rules shared by screener and calculator (Years 1–5 growth cap)
  fetchers/
    yahoo_finance.py           # Financials, beta, share count and analyst growth from Yahoo Finance
    finviz.py                  # 5Y EPS growth + beta from FinViz (nightly screener only — blocked from Render)

economic-moat/
  moat_analyzer.py             # Async orchestrator: 5 criterion agents + skeptic + synthesizer
  moat_scoring.py              # Deterministic rating rules (fact sheet, financial cap, score, label)
  moat_prompts.py              # System prompts for each agent
  run_moat_analysis.py         # Batch runner with 90-day result cache

scripts/
  fetch_sp500.py               # Batch DCF across ~500 S&P 500 tickers → data.json

docs/                          # GitHub Pages root
  index.html                   # Portfolio landing page
  projects/
    calculator/                # Interactive DCF calculator (calls live backend)
    moat/                      # AI moat analysis viewer (static, reads data.json)
    screener/                  # S&P 500 screener + per-stock overview (static)
```

## API endpoints (live backend)

- `GET /` → serves `index.html`
- `GET /api/fetch-stock/<symbol>` → financial data JSON (Yahoo Finance)
- `GET /api/health` → server status

---

## MCP Tools: code-review-graph

> **Status: MCP server connected.** Repo registered as `jun-xian-portfolio` (79 nodes, 774 edges). Prefer graph tools over Grep/Glob/Read:

| Tool | Use when |
|------|----------|
| `detect_changes` | Reviewing code changes — gives risk-scored analysis |
| `get_review_context` | Need source snippets for review — token-efficient |
| `get_impact_radius` | Understanding blast radius of a change |
| `get_affected_flows` | Finding which execution paths are impacted |
| `query_graph` | Tracing callers, callees, imports, tests, dependencies |
| `semantic_search_nodes` | Finding functions/classes by name or keyword |
| `get_architecture_overview` | Understanding high-level codebase structure |
| `refactor_tool` | Planning renames, finding dead code |
