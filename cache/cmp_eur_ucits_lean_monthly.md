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
| ma200 | +5.28% | +0.77 | +0.82 | -19.01% | +0.28 | +6.96% | +308.83% | +37.10% | +3.98% | 29.2 |
| ma200_adx@20 | +5.21% | +0.77 | +0.84 | -16.11% | +0.32 | +6.89% | +310.54% | +38.85% | +4.00% | 30.1 |
| ma200_adx@25 | +5.05% | +0.75 | +0.81 | -18.43% | +0.27 | +6.86% | +315.99% | +35.10% | +4.03% | 28.8 |
| ma200_adx@20+dwell5 | +5.86% | +0.86 | +0.91 | -16.62% | +0.35 | +6.87% | +307.01% | +47.57% | +4.14% | 28.0 |
| ma200_adx@20+momentum | +5.71% | +0.79 | +0.84 | -21.14% | +0.27 | +7.42% | +390.12% | +42.38% | +5.16% | 25.7 |
| S&P_BH | +12.34% | +0.83 | +1.03 | -33.63% | +0.37 | +15.39% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +7.98% | +1.17 | +1.23 | -20.14% | +0.40 | +6.75% | +0.00% | +0.00% | +0.00% | 0.0 |