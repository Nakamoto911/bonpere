# Selection-rule comparison

- Pool: `us_proxy_lean`  |  Window: `2007-01-01` → `2026-07-12`
- Allocator: `ew`  |  Rebalance frequency: `quarterly`  |  Drift threshold: `0.2`  |  Execution policy: `flip_only`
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
| ma200 | +6.01% | +0.68 | +0.74 | -26.24% | +0.23 | +9.15% | +195.95% | +79.53% | +3.54% | 13.0 |
| ma200_adx@20 | +6.17% | +0.71 | +0.77 | -20.89% | +0.30 | +8.99% | +186.48% | +79.03% | +3.35% | 12.3 |
| ma200_adx@25 | +6.15% | +0.67 | +0.73 | -24.76% | +0.25 | +9.53% | +196.86% | +80.48% | +3.40% | 15.3 |
| ma200_adx@20+dwell5 | +6.01% | +0.68 | +0.74 | -25.92% | +0.23 | +9.20% | +193.09% | +71.39% | +3.31% | 12.5 |
| ma200_adx@20+momentum | +4.96% | +0.57 | +0.59 | -24.80% | +0.20 | +9.21% | +219.98% | +54.19% | +3.30% | 12.3 |
| S&P_BH | +8.99% | +0.54 | +0.65 | -56.78% | +0.16 | +19.73% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +6.57% | +0.59 | +0.70 | -41.12% | +0.16 | +12.13% | +0.00% | +0.00% | +0.00% | 0.0 |