# bonpere — SPEC

**"Bon père de famille" multi-asset trend system for a French private investor
(taxable CTO).** Switches a broad book of ETFs between risk-on and **XEON**
(Xtrackers EUR Overnight Rate Swap — the cash leg), targeting steady returns
≈ EUR 60/40 with materially shallower drawdown and as few taxable trades per
year as possible. Systematic backtest / strategy research — not personalized
investment advice.

Distilled from the `xgb-hrp` project's empirical verdicts (its `MEMORY.md`,
2026-07-07 → 2026-07-12):

1. **Trend beats regime, structurally.** MA200 beat the JM/XGB vol-regime signal
   on all 12 assets and at every portfolio operating point; a 324-config grid
   never closed the gap. The XGB/JM layer is retired here.
2. **Tax is the binding constraint in a CTO.** PFU on every realized gain;
   selection-flip churn is the dominant lever on net return.
3. **EW ≥ HRP for return** (HRP = low-vol variant only; bond tilt costs ~1.4pp).
4. **No daily probability risk-monitor** (whipsaws; crash protection must come
   from the trend exits themselves).

Honest target, anchored on xgb-hrp evidence: **≈ match gross EUR-60/40 CAGR net
of tax, at roughly half its max drawdown, with ≤ ~8 trades/year.** The edge is
drawdown control + tax efficiency, not raw CAGR.

## §1 Architecture — three layers

### Layer 1 — Signal (per asset, long/flat, daily panel sampled monthly)

- Core: `ma200` — hold iff price ≥ SMA(`ma_window`=200). Warm-up defaults bull.
- Default: `ma200_adx` — stateful whipsaw filter: an MA200 flip is accepted only
  when close-only ADX(`adx_window`=14) ≥ `adx_threshold` (20 default); otherwise
  the held state persists. ADX warm-up → gate passes. `adx_threshold=0` ≡ ma200.
- `dwell_days` — optional N-day persistence before any flip is accepted.
- `momentum_overlay` — optional dual-momentum backstop: trailing 12-month total
  return must beat the cash leg's, else off (Antonacci absolute momentum).
- Monthly *execution* cadence supplies the "evaluated month-end" convention:
  signals are daily; the executor samples them on rebalance dates.

### Layer 2 — Allocation (sizing the risk-on sleeve)

- "On" assets form the risky sleeve; every "off" weight sits in the cash leg.
  Empty selection → 100% cash leg.
- Default `ew`; `inverse_vol` (90d) as the smoother variant; `hrp`
  (self-contained López-de-Prado implementation) as a research variant only.

### Layer 3 — Execution (tax-aware; ported verbatim from xgb-hrp)

- `flip_only` policy (default): sells fire only on selection flips (full exit)
  or to trim an overweight back to target+band (band as cap); buys never
  band-gated; pro-rata cash-constrained fills; deterministic iteration.
- Monthly cadence, `drift_threshold` 0.20.
- AVCO/PMP cost basis (French CTO law — FIFO is not valid), TC folded into
  basis on buys, `pfu_rate` 31.4% (statutory PFU 30% + CEHR approximation,
  carried over from xgb-hrp for comparability), 10-year loss carryforward with
  vintage aging, year-end settlement.
- Same-close execution: signal at t close, trade at t close, returns from t+1.
- **No risk monitor.** Fixed OFF by prior evidence; the code does not exist here.

## §2 Universes (`bonpere/pools.py`)

- `us_proxy` (12 US ETFs, = xgb-hrp `etf` pool, BIL cash) and `us_proxy_lean`
  (7 sleeves): **evidence** universes — long history incl. 2008; used to
  validate rules, never traded.
- `eur_ucits` (10 EUR-quoted UCITS, XEON.DE cash) and `eur_ucits_lean`
  (6 sleeves): the **live** universes. History ~2010+ → all 2008 evidence
  comes from the proxy pool; every report must say which universe it used.
- EUR benchmark: synthetic 60/40 (60% MSCI World EUNL.DE / 40% EUR govt
  EUNH.DE, monthly-rebalanced, gross). US benchmark: VSMGX + ^GSPC (price
  index — kept for comparability with xgb-hrp tables; flatters B&H ~2pp/yr).
- XEON is €STR-tracking, near-cash but not riskless; its actual return series
  is used, never a flat rate.

## §3 Acceptance criteria (per config, net of PFU + TC; benchmarks gross)

1. CAGR ≥ 60/40 benchmark − 0.5pp over the full window.
2. MDD ≤ ~half the 60/40 benchmark's.
3. Trades/yr ≤ 8 (swept constraint, not a hope).
4. Subperiod robustness: the config must hold (1)–(3) directionally in both
   halves of the window — no one-era configs.
5. Determinism: two `PYTHONHASHSEED` runs → byte-identical tables.
6. AVCO recompute: independent cost-basis re-walk matches to 1e-6.

## §4 Sweep axes (decide by robustness, not the peak)

Signal: ma_window {150,200} × adx_threshold {0,20,25} × dwell {0,5,10} ×
momentum_overlay {off,on}. Cadence {monthly,quarterly} × band {0.10–0.25}.
Sizing {ew, inverse_vol, hrp}. Pool {broad, lean}. Fixed: flip_only; no monitor.

## §5 Known caveats

- Close-only ADX (Yahoo Adj Close only) — a trend-strength proxy, not textbook
  Wilder ADX; don't over-fit its threshold.
- Single historical sample; drift-band ridge location is partly parameter luck
  (xgb-hrp subperiod evidence) — report ranges.
- Broad multi-asset trades more than a single-asset timer; the lean pools are
  the mitigation.
