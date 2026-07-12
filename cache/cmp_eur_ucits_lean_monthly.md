# Selection-rule comparison

- Pool: `eur_ucits_lean`  |  Window: `2010-01-01` → `2026-07-12`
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
| ma200 | +5.37% | +0.79 | +0.85 | -19.09% | +0.28 | +6.89% | +319.36% | +36.62% | +4.09% | 20.0 |
| ma200_adx@20 | +5.26% | +0.78 | +0.85 | -16.42% | +0.32 | +6.84% | +314.10% | +38.33% | +4.02% | 19.5 |
| ma200_adx@25 | +5.14% | +0.77 | +0.83 | -18.68% | +0.28 | +6.80% | +320.80% | +35.09% | +4.06% | 19.5 |
| ma200_adx@20+dwell5 | +5.81% | +0.86 | +0.91 | -16.48% | +0.35 | +6.80% | +314.62% | +46.16% | +4.17% | 19.6 |
| ma200_adx@20+momentum | +5.80% | +0.80 | +0.85 | -21.39% | +0.27 | +7.36% | +395.23% | +42.31% | +5.21% | 18.9 |
| S&P_BH | +12.34% | +0.83 | +1.03 | -33.63% | +0.37 | +15.39% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +7.98% | +1.17 | +1.23 | -20.14% | +0.40 | +6.75% | +0.00% | +0.00% | +0.00% | 0.0 |