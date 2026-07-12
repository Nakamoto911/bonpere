# Selection-rule comparison

- Pool: `us_proxy`  |  Window: `2007-01-01` → `2026-07-12`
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
| ma200 | +4.53% | +0.59 | +0.63 | -25.09% | +0.18 | +8.11% | +193.20% | +42.30% | +2.95% | 13.7 |
| ma200_adx@20 | +4.41% | +0.58 | +0.62 | -23.15% | +0.19 | +7.95% | +181.02% | +40.46% | +2.71% | 13.4 |
| ma200_adx@25 | +4.20% | +0.54 | +0.58 | -28.71% | +0.15 | +8.24% | +177.75% | +37.77% | +2.40% | 13.7 |
| ma200_adx@20+dwell5 | +4.94% | +0.64 | +0.68 | -20.06% | +0.25 | +8.01% | +172.88% | +46.90% | +2.75% | 12.7 |
| ma200_adx@20+momentum | +3.74% | +0.49 | +0.51 | -24.54% | +0.15 | +8.15% | +205.54% | +28.24% | +2.79% | 13.8 |
| S&P_BH | +8.99% | +0.54 | +0.65 | -56.78% | +0.16 | +19.73% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +6.57% | +0.59 | +0.70 | -41.12% | +0.16 | +12.13% | +0.00% | +0.00% | +0.00% | 0.0 |