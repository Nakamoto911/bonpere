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
| ma200 | +4.59% | +0.60 | +0.64 | -25.63% | +0.18 | +8.08% | +191.18% | +45.88% | +3.08% | 20.3 |
| ma200_adx@20 | +4.57% | +0.60 | +0.64 | -23.25% | +0.20 | +7.97% | +179.76% | +45.60% | +2.87% | 19.8 |
| ma200_adx@25 | +4.23% | +0.54 | +0.58 | -28.70% | +0.15 | +8.25% | +180.54% | +41.33% | +2.52% | 21.4 |
| ma200_adx@20+dwell5 | +4.92% | +0.65 | +0.69 | -20.18% | +0.24 | +7.91% | +171.42% | +48.82% | +2.76% | 19.6 |
| ma200_adx@20+momentum | +3.61% | +0.48 | +0.49 | -24.89% | +0.14 | +8.10% | +209.70% | +27.18% | +2.85% | 20.1 |
| S&P_BH | +8.99% | +0.54 | +0.65 | -56.78% | +0.16 | +19.73% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +6.57% | +0.59 | +0.70 | -41.12% | +0.16 | +12.13% | +0.00% | +0.00% | +0.00% | 0.0 |