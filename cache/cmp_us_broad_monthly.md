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
| ma200 | +5.02% | +0.64 | +0.67 | -20.88% | +0.24 | +8.15% | +291.96% | +52.99% | +4.48% | 22.4 |
| ma200_adx@20 | +5.26% | +0.67 | +0.69 | -20.55% | +0.26 | +8.19% | +287.53% | +57.61% | +4.53% | 22.0 |
| ma200_adx@25 | +5.24% | +0.65 | +0.68 | -29.71% | +0.18 | +8.38% | +248.41% | +63.11% | +4.01% | 22.1 |
| ma200_adx@20+dwell5 | +5.30% | +0.66 | +0.68 | -20.23% | +0.26 | +8.39% | +264.22% | +65.04% | +4.37% | 23.1 |
| ma200_adx@20+momentum | +4.22% | +0.55 | +0.56 | -30.10% | +0.14 | +8.19% | +347.10% | +37.58% | +4.86% | 21.3 |
| S&P_BH | +8.99% | +0.54 | +0.65 | -56.78% | +0.16 | +19.73% | +0.00% | +0.00% | +0.00% | 0.0 |
| 60_40 | +6.57% | +0.59 | +0.70 | -41.12% | +0.16 | +12.13% | +0.00% | +0.00% | +0.00% | 0.0 |
