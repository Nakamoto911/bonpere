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
| ma200 | +5.53% | +0.74 | +0.76 | -25.16% | +0.22 | +7.64% | +188.60% | +43.14% | +2.47% | 20.5 |
| ma200_adx@20 | +5.76% | +0.77 | +0.79 | -24.67% | +0.23 | +7.62% | +184.32% | +45.75% | +2.46% | 18.9 |
| ma200_adx@25 | +5.53% | +0.74 | +0.76 | -27.03% | +0.20 | +7.65% | +175.05% | +42.69% | +2.29% | 18.7 |
| ma200_adx@20+dwell5 | +6.94% | +0.92 | +0.93 | -23.99% | +0.29 | +7.65% | +171.42% | +47.69% | +2.40% | 23.2 |
| ma200_adx@20+momentum | +5.45% | +0.70 | +0.69 | -27.64% | +0.20 | +8.07% | +216.06% | +41.35% | +2.80% | 18.6 |
| S&P_BH | +12.34% | +0.83 | +1.03 | -33.63% | +0.37 | +15.39% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +7.98% | +1.17 | +1.23 | -20.14% | +0.40 | +6.75% | +0.00% | +0.00% | +0.00% | 0.0 |