# Selection-rule comparison

- Pool: `eur_ucits_lean`  |  Window: `2010-01-01` → `2026-07-12`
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
| ma200 | +5.36% | +0.78 | +0.82 | -20.49% | +0.26 | +7.00% | +189.29% | +33.46% | +2.30% | 8.9 |
| ma200_adx@20 | +5.45% | +0.79 | +0.83 | -18.52% | +0.29 | +7.06% | +189.79% | +32.84% | +2.31% | 8.8 |
| ma200_adx@25 | +4.55% | +0.67 | +0.71 | -20.41% | +0.22 | +7.03% | +197.45% | +23.53% | +2.24% | 9.5 |
| ma200_adx@20+dwell5 | +5.54% | +0.83 | +0.88 | -16.91% | +0.33 | +6.77% | +206.97% | +30.22% | +2.48% | 10.5 |
| ma200_adx@20+momentum | +5.21% | +0.74 | +0.76 | -18.98% | +0.27 | +7.19% | +220.96% | +27.53% | +2.60% | 9.1 |
| S&P_BH | +12.34% | +0.83 | +1.03 | -33.63% | +0.37 | +15.39% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +7.98% | +1.17 | +1.23 | -20.14% | +0.40 | +6.75% | +0.00% | +0.00% | +0.00% | 0.0 |