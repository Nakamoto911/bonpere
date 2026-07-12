# Selection-rule comparison

- Pool: `us_proxy_lean`  |  Window: `2007-01-01` → `2026-07-12`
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
| ma200 | +6.47% | +0.75 | +0.79 | -22.04% | +0.29 | +8.96% | +307.71% | +84.98% | +5.60% | 26.5 |
| ma200_adx@20 | +6.45% | +0.74 | +0.78 | -22.58% | +0.29 | +9.01% | +305.52% | +84.16% | +5.53% | 25.8 |
| ma200_adx@25 | +6.64% | +0.75 | +0.80 | -21.07% | +0.32 | +9.14% | +288.02% | +93.46% | +5.27% | 30.0 |
| ma200_adx@20+dwell5 | +6.74% | +0.76 | +0.81 | -21.67% | +0.31 | +9.19% | +281.85% | +94.74% | +5.16% | 28.5 |
| ma200_adx@20+momentum | +5.56% | +0.65 | +0.69 | -28.25% | +0.20 | +8.92% | +375.94% | +64.65% | +6.06% | 24.9 |
| S&P_BH | +8.99% | +0.54 | +0.65 | -56.78% | +0.16 | +19.73% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +6.57% | +0.59 | +0.70 | -41.12% | +0.16 | +12.13% | +0.00% | +0.00% | +0.00% | 0.0 |