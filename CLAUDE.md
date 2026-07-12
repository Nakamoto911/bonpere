# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`bonpere` is a tax-first, multi-asset trend-following backtest system for a
French private investor trading a taxable account (CTO). MA200(+ADX) trend
signals over a broad ETF book, risk-off routes to **XEON** (cash leg),
tax-aware `flip_only` execution with AVCO/PMP cost basis and PFU. It is a
systematic backtest/research tool, not personalized investment advice.

It is a research port of a sister project, `xgb-hrp` (`/Users/user2/Documents/Code/xgb-hrp`,
read-only reference) — bonpere keeps that project's validated executor/tax
engine and signal-vs-regime verdicts (trend beats a vol-regime model
structurally; tax churn is the binding constraint; EW ≥ HRP; no daily risk
monitor) and drops its ML regime layer entirely.

Read [SPEC.md](SPEC.md) first — it is the authoritative strategy definition
(three-layer architecture, universes, acceptance criteria, sweep axes,
caveats). [docs/PORTING.md](docs/PORTING.md) documents the module-by-module
port contract from xgb-hrp, useful when the *history* of a design decision
matters (e.g. why `fill_mode` has two variants). [MEMORY.md](MEMORY.md) is a
running research log (newest first) of empirical findings, sweep results, and
decisions that are not recoverable from the code — check it before re-deriving
a conclusion (e.g. "why is momentum_overlay off by default").

## Commands

```bash
# Setup (already done in this repo's .venv; re-run only if the venv is missing)
python3.11 -m venv .venv && .venv/bin/pip install -e ".[dev]"

# Tests — fully offline (network is faked/monkeypatched), fast (<3s)
.venv/bin/python -m pytest                       # full suite
.venv/bin/python -m pytest tests/test_executor.py               # one file
.venv/bin/python -m pytest tests/test_executor.py::test_name -v # one test
.venv/bin/python -m pytest -k "adx"               # by keyword

# Lint
.venv/bin/ruff check .

# Live/network-touching commands (fetch via yfinance, hit Parquet cache under cache/)
.venv/bin/python scripts/verify_universe.py                 # audit EUR UCITS tickers on Yahoo
.venv/bin/python run_pipeline.py --pool us_proxy             # data → signals → backtest → report
.venv/bin/python run_pipeline.py --pool us_proxy --phase backtest   # run one phase
.venv/bin/python scripts/compare_rules.py --pool us_proxy    # rule-variant comparison table
.venv/bin/python scripts/sweep.py --pool us_proxy --dry-run  # list the SPEC §4 grid without running
.venv/bin/python scripts/sweep.py --pool us_proxy            # full grid sweep (ProcessPoolExecutor)
```

Determinism matters here (SPEC §3.5): two runs with different
`PYTHONHASHSEED` must produce byte-identical trade tables. Never introduce
unsorted set/dict iteration on a path that reaches `trades` or the selection
panel — existing code marks these spots with a `sorted(...)` comment; follow
that convention for anything new.

## Architecture — three layers (SPEC.md §1)

The pipeline is `data → signals → allocator → executor → performance`,
driven end-to-end by [run_pipeline.py](run_pipeline.py) (`--phase
data|signals|backtest|report|all`) or by the research harnesses in `scripts/`.

1. **Signal** ([bonpere/signals.py](bonpere/signals.py), indicators in
   [bonpere/indicators.py](bonpere/indicators.py)) — per-asset, long/flat,
   daily. `apply_rule(prices, config, rf_prices=...)` returns a long panel
   `[symbol, date, selected]`. Rule stack applied in order per symbol: raw
   `ma200` (price ≥ SMA, warm-up defaults bull) → optional stateful ADX gate
   (`ma200_adx`, a flip is accepted only when close-only ADX clears
   `adx_threshold`, else the held state persists; `adx_threshold=0` ≡ `ma200`
   exactly) → optional `dwell_days` persistence filter → optional momentum
   overlay (Antonacci absolute momentum vs the cash leg) → a final NaN-price
   mask. The ADX/dwell stages are genuinely stateful (small per-symbol Python
   loops over the whole date range — deliberate, not an oversight); everything
   else is vectorized pandas/numpy. This module has no xgb-hrp ancestor — it
   replaces that project's ML forecast layer.

2. **Allocator** ([bonpere/allocator.py](bonpere/allocator.py)) — sizes the
   risk-on sleeve. `allocate(returns, selected, config)` dispatches to `ew`
   (default), `inverse_vol` (90d trailing vol, with a zero-variance/flat-series
   guard that falls back to EW), or `hrp` (self-contained López de Prado
   hierarchical risk parity — correlation distance → scipy linkage →
   quasi-diagonalization → recursive bisection; no RMT denoiser, research
   variant only, not the default). Empty selection → empty Series; caller
   routes 100% to the cash leg.

3. **Executor** ([bonpere/executor.py](bonpere/executor.py)) — the crown
   jewel, ported bit-for-bit from xgb-hrp and validated against it via an
   exact-reproduction fidelity gate (see MEMORY.md 2026-07-12). Walks the
   backtest day by day; on scheduled rebalance dates it samples the selection
   panel as-of that date, runs the allocator, and trades toward target weights
   under `config.execution_policy`:
   - `flip_only` (default, tax-aware) — sells fire only on a full selection
     exit or to trim an overweight back to `target + drift_threshold` (the
     band is a *cap*, never a re-band trigger); buys are never band-gated.
   - `drift_band` — the band is a *trigger*: any `|Δw| ≥ drift_threshold`
     trades all the way back to target, realizing gains just to re-band.

   Cash-constrained buy fills follow `config.fill_mode`: `prorata` (default —
   every buy leg scaled by the same cash/total factor, order-independent) or
   `sequential` (fills in sorted-symbol order; kept only because it's what the
   xgb-hrp fidelity gate reproduces byte-for-byte — see MEMORY.md for the
   ~0.3–0.4pp fill-order artifact this produces).

   Cost basis is **AVCO/PMP** (`AVCOLedger`) — French tax law requires average
   cost, not FIFO; transaction costs roll into basis on buys; avg_cost is
   unchanged on a partial sell, reset to NaN on a full exit. `TaxBook` settles
   annually: PFU (`pfu_rate`, default 31.4%) on positive net realized gains,
   FIFO-by-vintage loss carryforward aging out after `loss_carryforward_years`.
   Same-close execution: signal read at t close, trade fills at t close,
   returns accrue from t+1. **There is no daily risk monitor** — that layer
   was retired at the xgb-hrp verdict and must never be reintroduced here
   (see docs/PORTING.md).

4. **Performance** ([bonpere/performance.py](bonpere/performance.py)) —
   `compute_metrics` (CAGR/Sharpe/Sortino/MDD/Calmar/ann_vol/hit_rate/
   tax_drag/tc_drag — Sharpe uses raw returns, no rf subtraction, a known,
   deliberately-kept caveat), `compute_trades_per_year`, sub-period
   decomposition (GFC/Recovery/Late_Cycle/COVID/Post_COVID, clipped/skipped
   rather than crashed when the backtest window doesn't cover a period),
   gross benchmark NAVs (buy-and-hold + 60/40 — either a listed fund or the
   pool's `synthetic_6040` monthly-rebalanced recipe), and Markdown report
   rendering (`build_report` / `write_report`).

Supporting modules:
- [bonpere/config.py](bonpere/config.py) — `Config`, a frozen pydantic model,
  the single source of truth for every run-time knob (mirrors SPEC.md
  §Config exactly; read it before adding a new field). Pool-derived defaults
  (risk-free ticker, benchmarks) are resolved automatically from
  `bonpere.pools` when omitted.
- [bonpere/pools.py](bonpere/pools.py) — `POOLS` / `get_pool(name)`. Two
  families: `us_proxy`(`_lean`) is the long-history (2007+, includes the GFC)
  US-listed **evidence** universe used to validate rules, never traded live;
  `eur_ucits`(`_lean`) is the EUR-quoted, ~2010+-history **live** universe a
  French CTO investor actually trades. `_lean` variants hold fewer/broader
  sleeves — the dominant lever for cutting trades/yr, since each sleeve flips
  roughly once a year. Any report or comparison must state which universe
  produced it; EUR pools carry no 2008-crash evidence.
- [bonpere/data.py](bonpere/data.py) — parallel per-ticker yfinance fetch
  (ThreadPoolExecutor, Adjusted Close only), an inlined cleaning pipeline
  (flat-head trim + 3-day centered median filter — ported verbatim from
  xgb-hrp's vendored `hrp_engine.data.clean_prices` so cached panels stay
  bit-comparable), and Parquet caching under `cache/` keyed by
  `{pool}_{start}_{end}_{feature_version}`. Bump `Config.feature_version` to
  invalidate caches after a data/cleaning change.

## Working in this repo

- **The executor is validated, not exploratory.** Any change to
  `executor.py`'s trade-planning, AVCO, or tax logic must keep the fidelity
  gate reproducible (see docs/PORTING.md and the 2026-07-12 MEMORY.md entry)
  and should be treated as high-risk; check MEMORY.md for prior findings
  before changing execution/tax semantics — several subtle correctness fixes
  (pro-rata fills, the NaN-price panel mask, the inverse_vol zero-variance
  guard) were adversarial-review findings, not obvious from a first read.
- **No daily risk monitor, no ML/regime layer.** Both were deliberately
  retired based on xgb-hrp's empirical verdicts. Do not reintroduce
  `bear_prob`/`p_bear`/risk-event machinery even if you see references to it
  in xgb-hrp or docs/PORTING.md's "port contract" — those references describe
  what to *delete*, not what to build.
  - `momentum_overlay` and the `hrp` allocator are shipped as sweepable
  research variants, not the recommended defaults (`ew` and no overlay win on
  the evidence so far) — don't quietly flip the defaults without a MEMORY.md
  entry citing the sweep that justifies it.
- **Two universes, different purposes.** Never present a `us_proxy*` (or any
  pre-2010) result as evidence for the EUR live strategy, or vice versa — the
  EUR pools have no GFC-era data. Every generated report should say which pool
  it used.
- **Tests are fully offline.** `tests/test_data.py` fakes yfinance at the
  module level and monkeypatches the fetch layer; other test files use
  synthetic hand-built price panels. Don't add tests that hit the network —
  network-bound checks belong in `scripts/verify_universe.py`, which is
  explicitly exempted from the "no network" convention because probing Yahoo
  ticker availability is its whole job.
- Research findings, sweep results, and decisions with reasoning that isn't
  recoverable from the code belong in `MEMORY.md` (newest entry first, same
  convention as xgb-hrp) — not as code comments and not as new `.md` files
  in `docs/`.
