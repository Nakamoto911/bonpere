# Selection-rule comparison

- Pool: `us_proxy`  |  Window: `2007-01-01` → `2026-07-12`
- Allocator: `ew`  |  Rebalance frequency: `monthly`  |  Drift threshold: `0.2`  |  Execution policy: `flip_only`
- Benchmarks: B&H `^GSPC`  |  60/40 listed fund `VSMGX`
- Strategy rows are **NET** of PFU tax (rate=31.4%) and transaction costs (5.0 bps); benchmark rows (`S&P_BH`, `60_40`) are **GROSS** (no tax/costs).

Variants:
  - `ma200`: signal_rule=`ma200` ma_window=200 adx_threshold=20.0 dwell_days=0 momentum_overlay=False
  - `ma200_adx@20`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=20.0 dwell_days=0 momentum_overlay=False
  - `ma200_adx@25`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=25.0 dwell_days=0 momentum_overlay=False
  - `ma200_adx@20+dwell5`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=20.0 dwell_days=5 momentum_overlay=False
  - `ma200_adx@20+momentum`: signal_rule=`ma200_adx` ma_window=200 adx_threshold=20.0 dwell_days=0 momentum_overlay=True

| Series | CAGR | Sharpe | Sortino | MDD | Calmar | Ann. Vol | Ann. Turnover | Tax Drag | TC Drag | Trades/yr |
|---|---|---|---|---|---|---|---|---|---|---|
| ma200 | +5.01% | +0.64 | +0.67 | -21.26% | +0.24 | +8.10% | +295.50% | +56.06% | +4.64% | 38.9 |
| ma200_adx@20 | +5.48% | +0.69 | +0.71 | -20.95% | +0.26 | +8.24% | +290.61% | +65.14% | +4.85% | 38.7 |
| ma200_adx@25 | +5.55% | +0.69 | +0.71 | -29.00% | +0.19 | +8.36% | +250.32% | +71.15% | +4.28% | 44.7 |
| ma200_adx@20+dwell5 | +5.23% | +0.66 | +0.68 | -20.68% | +0.25 | +8.27% | +262.05% | +65.12% | +4.33% | 42.2 |
| ma200_adx@20+momentum | +4.31% | +0.56 | +0.58 | -29.61% | +0.15 | +8.10% | +348.78% | +41.58% | +4.99% | 37.8 |
| S&P_BH | +8.99% | +0.54 | +0.65 | -56.78% | +0.16 | +19.73% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +6.57% | +0.59 | +0.70 | -41.12% | +0.16 | +12.13% | +0.00% | +0.00% | +0.00% | 0.0 |