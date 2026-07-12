# Porting contract — xgb-hrp → bonpere

Source repo: `/Users/user2/Documents/Code/xgb-hrp` (read-only reference).
Target repo: `/Users/user2/Documents/Code/bonpere`.

Every module below is ported from its xgb-hrp counterpart. The prime directive:
**the executor/tax engine semantics must survive the port bit-for-bit** — it is
the validated crown jewel. The XGB/JM regime layer and the daily risk monitor
are RETIRED and must not survive the port in any form.

Run tests with: `cd /Users/user2/Documents/Code/bonpere && .venv/bin/python -m pytest`

## Shared conventions (all modules)

- Package name: `bonpere` (never `pipeline` — avoids shadowing xgb-hrp's package).
- Config object: `bonpere.config.Config` (frozen pydantic). Already written; read it
  before porting — field names differ from xgb-hrp's `PipelineConfig`
  (no JM/XGB fields, no risk-monitor fields, new signal fields).
- Pools: `bonpere.pools.POOLS` / `get_pool(name)` — already written.
- Prices: wide `pd.DataFrame`, DatetimeIndex × ticker columns, Adjusted Close only.
- Selection panel: long `pd.DataFrame` with columns `[symbol, date, selected]`
  (`selected` bool, daily rows for every risky ticker). This REPLACES xgb-hrp's
  forecast panel: no p_bull/p_bear columns exist anywhere in bonpere.
- Keep the source file's docstring style, determinism guards (`sorted(...)` over
  any set/dict iteration that reaches trades), and NaN-safety conventions.

## Module: data.py

Source: `pipeline/data.py` (209 lines). Target: `bonpere/data.py`.

- `load_prices(config, *, force_refresh=False, max_workers=12) -> pd.DataFrame` —
  risky tickers from `get_pool(config.pool).tickers`, parquet-cached under
  `config.cache_dir`, cache key includes pool/start/end/feature_version.
- `load_risk_free(config, *, force_refresh=False) -> pd.Series` — the pool's
  cash-leg ticker.
- `load_benchmarks(config, *, force_refresh=False) -> pd.DataFrame` — benchmark_bh
  and (if set) benchmark_6040 tickers.
- Port `_fetch_one_ticker` / `_fetch_all_parallel` (Adj Close only, threaded)
  as-is. xgb-hrp calls the vendored `hrp_data.clean_prices` (flat-trim + 3-day
  median filter) — read `vendor/hrp/hrp_engine/data.py` and INLINE that cleaning
  logic here (a private `_clean_prices`); no vendor imports may survive.
- Remove: pool→vendor delegation (`get_universe_tickers`), FRED anything.

## Module: signals.py  (replaces forecast.py — the one genuinely NEW module)

Source for interface: `pipeline/forecast.py` (`apply_rule`, `rule_ma200`);
source for indicators: `pipeline/indicators.py` (port `sma_bear_signal`-style
SMA logic, `adx`, keeping the close-only-ADX caveat docstring).
Target: `bonpere/signals.py` (indicators inline or as `bonpere/indicators.py`,
porter's choice — keep it to these two files max).

- `apply_rule(prices: pd.DataFrame, config: Config, *, rf_prices: pd.Series | None = None) -> pd.DataFrame`
  → long `[symbol, date, selected]`, one row per (risky ticker, trading day).
- Rules (`config.signal_rule`):
  - `ma200`: selected = price >= SMA(ma_window). Warm-up (SMA NaN, price exists)
    defaults to SELECTED (bull) — same convention as xgb-hrp `rule_ma200`.
  - `ma200_adx`: STATEFUL gate. Walk each symbol's days in order, holding a
    current on/off state (initial state = the ma200 warm-up convention). When the
    raw ma200 signal disagrees with the held state, the flip is accepted ONLY if
    ADX(adx_window) >= config.adx_threshold on that day (trend strength
    confirmed); otherwise the held state persists. ADX NaN (warm-up) → treat the
    gate as passed (fall back to raw ma200; do NOT freeze the state on warm-up).
    `adx_threshold == 0` must reproduce `ma200` exactly.
- `dwell_days` post-filter (applies to every rule): a state flip is accepted only
  after the RAW rule output has persisted in the new state for `dwell_days`
  consecutive trading days (0 = off). Applied after the ADX gate, before the
  momentum overlay. Stateful per symbol.
- `momentum_overlay` (if config.momentum_overlay): AND-mask — selected only if
  trailing `momentum_lookback_days` total return of the asset > that of the
  risk-free series (`rf_prices` required in that case; raise ValueError if absent).
  Warm-up (either return undefined) → overlay passes (no veto).
- Pure pandas/numpy; per-symbol Python loops over days are ACCEPTABLE for the
  stateful gates (12 assets × ~5000 days is trivial); vectorize the stateless parts.

## Module: allocator.py

Source: `pipeline/allocator.py` (162 lines). Target: `bonpere/allocator.py`.

- `allocate(returns: pd.DataFrame, selected: list[str], config: Config) -> pd.Series`
  — long-only weights summing to 1.0; empty `selected` → empty Series (caller
  routes to cash); singleton → weight 1.0. Keep the validation/renormalization.
- `ew`: port as-is. NEW `inverse_vol`: weights ∝ 1/σ_i, σ over trailing
  `config.inverse_vol_lookback_days` daily returns (min_periods = lookback//2;
  assets with undefined σ get the equal-weight fallback of the same call).
- `hrp`: SELF-CONTAINED port — read `vendor/hrp/hrp_engine/` (`optimize_hrp` and
  its helpers) and inline the algorithm (correlation-distance → scipy linkage
  per `config.hrp_linkage` → quasi-diagonalization → recursive bisection).
  Lookback `config.hrp_lookback_years * 252` days; fall back to EW when the
  lookback window is too short (same guard as the source). DROP the RMT
  denoiser and the `bisection`/`denoise` options — plain LdP HRP only.
- Drop: momentum_30d, min_vol_30d.

## Module: executor.py  (CROWN JEWEL — port, do not redesign)

Source: `pipeline/executor.py` (551 lines). Target: `bonpere/executor.py`.

Preserve VERBATIM (same classes, same math, same iteration order):
- `AVCOLedger` — average-cost basis, TC folded into basis on buys, avg_cost
  unchanged on partial sells, NaN reset on full exit.
- `TaxBook` — realized gains/losses, year-end `settle_year` netting against
  vintage-aged loss carryforward (FIFO by vintage, `loss_carryforward_years`),
  `pfu_rate` on positive net.
- `_trade_to_target` — BOTH `drift_band` and `flip_only` policies, the band
  gate semantics, pro-rata scaling of cash-constrained buys, `sorted(...)`
  determinism guard, sell-side TC, buy-side TC-into-basis.
- `_rebalance_dates` — pandas anchor mapping (W-FRI/BME/BQE/BYE, semi-annual =
  quarterly filtered to months {6,12}).
- Same-close execution timing (signal at t close, trade at t close, returns
  accrue from t+1) and the year-end + final-year tax settlement placement.

Adapt:
- `Executor(config, prices, selection_panel, initial_capital=config.initial_capital)`
  — `selection_panel` is the long `[symbol, date, selected]` panel; on each
  rebalance date the selected list = symbols with `selected == True` on that
  date (use the last available row at-or-before the date, same as-of logic the
  source uses for its forecast panel). Empty selection → 100% risk-free.
- DELETE COMPLETELY: risk monitor (trigger/clearance/dwell/reenter), pending
  risk-off drain, `risk_events`, and every `bear_prob`/`p_bear` reference.
  `BacktestResult` loses `risk_events`; keeps
  `nav, weights, trades, tax_history, total_tc, total_tax, final_carryforward`.

## Module: performance.py

Source: `pipeline/performance.py` (322 lines). Target: `bonpere/performance.py`.

- Port `compute_metrics` (CAGR/Sharpe/Sortino/MDD/Calmar/ann_vol/hit_rate/
  tax_drag/tc_drag), `compute_turnover_annual`, `sub_period_metrics` unchanged.
  KEEP the known caveat comment that Sharpe uses raw returns (no rf subtraction).
- Trades/yr metric: count of trade rows / years (as in xgb-hrp's compare script)
  — expose it here as `compute_trades_per_year(trades, nav)`.
- Benchmarks: port `build_buy_and_hold_nav`; NEW
  `build_synthetic_6040_nav(prices: pd.DataFrame, weights: dict[str, float]) -> pd.Series`
  — monthly-rebalanced, gross (no tax/TC), normalized to the strategy's start
  NAV; used when the pool has a `synthetic_6040` recipe instead of a listed fund.
- `build_report(...)` / markdown rendering: port, drop risk-monitor lines from
  the header, add signal_rule/adx_threshold/dwell/momentum_overlay lines.
- Sub-periods: make the GFC row conditional on the window actually covering it
  (EUR pools start 2010) — skip, don't crash.

## Tests

Source: `/Users/user2/Documents/Code/xgb-hrp/tests/` — adapt everything
executor/allocator/performance/data-shaped; drop everything XGB/JM/monitor-
shaped. New signal tests must cover: ma200 warm-up convention, ADX gate holds
state below threshold / flips above, `adx_threshold=0 ≡ ma200`, dwell delays a
flip by exactly N days, momentum overlay veto, empty selection day.
Executor tests must keep: AVCO recompute (independent re-walk), flip_only
never-sells-without-flip, drift_band re-band trigger, pro-rata cash scaling,
year-end netting + carryforward aging, determinism (two hash seeds → identical
trades).
