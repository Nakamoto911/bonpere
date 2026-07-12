# Selection-rule comparison

- Pool: `eur_ucits`  |  Window: `2010-01-01` → `2026-07-12`
- Allocator: `ew`  |  Rebalance frequency: `quarterly`  |  Drift threshold: `0.2`  |  Execution policy: `flip_only`
- Benchmarks: B&H `EUNL.DE`  |  60/40 synthetic recipe `{'EUNL.DE': 0.6, 'EUNH.DE': 0.4}` (monthly-rebalanced, gross)
- Strategy rows are **NET** of PFU tax (rate=31.4%) and transaction costs (5.0 bps); benchmark rows (`S&P_BH`, `60_40`) are **GROSS** (no tax/costs).

Variants:
  - `ma200`: signal_rule=`ma200` ma_window=200 adx_threshold=20.0 dwell_days=0 momentum_overlay=False
  - `ma200_adx@20`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=20.0 dwell_days=0 momentum_overlay=False
  - `ma200_adx@25`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=25.0 dwell_days=0 momentum_overlay=False
  - `ma200_adx@20+dwell5`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=20.0 dwell_days=5 momentum_overlay=False
  - `ma200_adx@20+momentum`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=20.0 dwell_days=0 momentum_overlay=True

| Series | CAGR | Sharpe | Sortino | MDD | Calmar | Ann. Vol | Ann. Turnover | Tax Drag | TC Drag | Trades/yr |
|---|---|---|---|---|---|---|---|---|---|---|
| ma200 | +5.71% | +0.77 | +0.79 | -24.97% | +0.23 | +7.57% | +189.92% | +41.72% | +2.49% | 13.7 |
| ma200_adx@20 | +5.70% | +0.78 | +0.80 | -24.16% | +0.24 | +7.47% | +187.16% | +40.31% | +2.45% | 13.1 |
| ma200_adx@25 | +5.45% | +0.75 | +0.77 | -26.28% | +0.21 | +7.46% | +177.11% | +37.94% | +2.26% | 12.8 |
| ma200_adx@20+dwell5 | +6.82% | +0.90 | +0.92 | -23.26% | +0.29 | +7.62% | +175.20% | +43.15% | +2.39% | 13.9 |
| ma200_adx@20+momentum | +5.37% | +0.70 | +0.69 | -26.72% | +0.20 | +7.96% | +216.19% | +37.93% | +2.74% | 13.4 |
| S&P_BH | +12.34% | +0.83 | +1.03 | -33.63% | +0.37 | +15.39% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +7.98% | +1.17 | +1.23 | -20.14% | +0.40 | +6.75% | +0.00% | +0.00% | +0.00% | 0.0 |