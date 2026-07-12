# Selection-rule comparison

- Pool: `eur_ucits`  |  Window: `2010-01-01` → `2026-07-12`
- Allocator: `ew`  |  Rebalance frequency: `monthly`  |  Drift threshold: `0.2`  |  Execution policy: `flip_only`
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
| ma200 | +6.92% | +0.90 | +0.91 | -23.33% | +0.30 | +7.78% | +262.68% | +62.29% | +3.92% | 22.9 |
| ma200_adx@20 | +7.13% | +0.92 | +0.91 | -24.28% | +0.29 | +7.84% | +258.13% | +69.21% | +3.99% | 23.0 |
| ma200_adx@25 | +6.87% | +0.91 | +0.91 | -25.77% | +0.27 | +7.66% | +259.55% | +61.89% | +3.94% | 21.0 |
| ma200_adx@20+dwell5 | +6.82% | +0.92 | +0.93 | -23.16% | +0.29 | +7.47% | +262.30% | +62.75% | +3.92% | 23.6 |
| ma200_adx@20+momentum | +6.94% | +0.84 | +0.82 | -28.65% | +0.24 | +8.44% | +314.77% | +62.88% | +4.71% | 21.6 |
| S&P_BH | +12.34% | +0.83 | +1.03 | -33.63% | +0.37 | +15.39% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +7.98% | +1.17 | +1.23 | -20.14% | +0.40 | +6.75% | +0.00% | +0.00% | +0.00% | 0.0 |