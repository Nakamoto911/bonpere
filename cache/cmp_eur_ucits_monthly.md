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
| ma200 | +6.43% | +0.85 | +0.85 | -23.72% | +0.27 | +7.74% | +262.01% | +55.75% | +3.84% | 39.5 |
| ma200_adx@20 | +6.93% | +0.90 | +0.89 | -24.22% | +0.29 | +7.81% | +254.94% | +66.20% | +3.92% | 46.1 |
| ma200_adx@25 | +6.55% | +0.86 | +0.86 | -26.14% | +0.25 | +7.70% | +258.01% | +58.46% | +3.89% | 39.4 |
| ma200_adx@20+dwell5 | +6.93% | +0.93 | +0.94 | -22.76% | +0.30 | +7.50% | +261.94% | +65.33% | +3.97% | 43.5 |
| ma200_adx@20+momentum | +6.96% | +0.84 | +0.83 | -27.55% | +0.25 | +8.40% | +312.12% | +62.84% | +4.67% | 36.6 |
| S&P_BH | +12.34% | +0.83 | +1.03 | -33.63% | +0.37 | +15.39% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +7.98% | +1.17 | +1.23 | -20.14% | +0.40 | +6.75% | +0.00% | +0.00% | +0.00% | 0.0 |