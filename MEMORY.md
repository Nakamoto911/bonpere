# Project research log — bonpere

Durable findings and decisions that aren't recoverable from the code or git
history. Newest first. Same convention as xgb-hrp: keep entries short; link to
the scripts/commits that produced them.

---
## 2026-07-12 — Adversarial review fixes + pro-rata fills landed; corrected (artifact-free) headline numbers

**Review** (4 sonnet dimensions, 2 adversarial refuters per finding): 9 raw findings,
**3 confirmed** — (1) inverse_vol's 1e-6 floor let a flat/stale series grab 99.96% of the
sleeve → zero-variance now pins to the EW fallback; (2) trades/yr + turnover missing from
report headline (SPEC §3 metric) → added; (3) selected=True possible on NaN-price days under
the stateful ADX/dwell gates (reproduced 117/300 trials; executor's tradeable filter blocked
bad trades, but panel invariant now enforced by a final NaN mask — state still bridges 1-day
gaps, zero re-entry churn). 6 plausible findings refuted (incl. all HRP-math claims).

**Pro-rata fills** shipped as `fill_mode` config: `prorata` (default; order-independent,
per xgb-hrp 9aed15b) / `sequential` (fidelity mode). **Fidelity gate re-verified EXACT under
sequential after all fixes** (+4.03%/0.51/−26.85%/197.4%/34.55%/12.4). 181 tests green.
Default rebalance_frequency flipped monthly→quarterly per the evidence grids.

**Corrected headline (prorata; the sequential tables were flattered ~0.3–0.4pp by
fill-order luck — same effect 9aed15b documented in xgb-hrp):**

| Candidate (ew/quarterly/0.20/flip_only, ma200_adx@20) | CAGR | MDD | tr/yr | H1 | H2 |
|---|---|---|---|---|---|
| us_proxy_lean 2007→ | **+6.17%** | **−20.9%** | 12.3 | +4.80%/−18.6% | +7.66%/−20.9% |
| eur_ucits_lean 2010→ | +5.26% | −18.1% | 11.6 | +4.23%/−18.1% | +6.33%/−12.6% |
| (benchmarks gross) | 60/40 US 6.57%/−41.1% | EUR 7.98%/−20.1% | | | |

(eur dwell5 variant: 5.61%/−17.65%/13.3 — still the best EUR row; keep dwell in the sweep.)

**Known trade-off shipped with prorata: leg spray.** Scaling every buy leg partially fills
ALL underweights (candidate tr/yr 9.4→12.3). The trades/yr acceptance (≤8) is now missed on
leg count while quarterly = only 4 execution sittings/yr. **Top lever identified for next
session: top-up policy** — min-fill notional (skip legs < ~1% NAV) or route residual cash to
the cash leg (XEON/BIL yields, so no zero-yield drag), reclaiming both the trade count and
some TC. All 8 tables regenerated: `cache/cmp_{pool}_{freq}.md`.

---
## 2026-07-12 — First full evidence run: lean+quarterly+ADX@20 hits the mandate on the proxy pool; EUR window is honest about tax

**Grids run** (ew / 0.20 band / flip_only, net PFU 31.4% + 5bps; benchmarks gross):
pool {us_proxy, us_proxy_lean} × freq {monthly, quarterly} 2007→2026;
{eur_ucits, eur_ucits_lean} × {monthly, quarterly} 2010→2026.
Tables: `cache/cmp_*.md`. Variants: ma200, ma200_adx@{20,25}, +dwell5, +momentum.

**Production candidate: us_proxy_lean / quarterly / ma200_adx@20 —
+6.56% net CAGR / −21.1% MDD / 9.4 tr-yr / Sharpe 0.74** vs 60/40 gross
6.57% / −41.1%. Mandate effectively hit on the evidence universe (CAGR parity
net-of-tax at half the drawdown; trades near the ≤8 target).

Reads:
1. **Lean (7 sleeves) ≫ broad (12)**: +1.3pp CAGR, −30% trades. Sleeve count is
   the dominant trade-count lever, as designed.
2. **ADX@20 earns its keep at quarterly-lean** (−5.2pp MDD, fewer trades);
   **ADX@25 blocks crash exits** (MDD −29.7% on broad-monthly) — threshold is
   asymmetric-risk; consider entries-only gating as a future variant.
3. **Momentum overlay rejected**: worse in all 6 tables (sits out recoveries).
4. **Monthly cadence rejected**: ~2× trades, tax drag up to 95%, ≤ +0.4pp CAGR.
5. **dwell5 helps on EUR consistently** (+0.1–0.6pp, shallower MDD), mixed on
   US — keep as sweep axis, not default.
6. **EUR live window (2010+, no GFC) is honest**: lean/quarterly/ADX@20 =
   5.45% net / −18.5% / 8.8 tr-yr vs synthetic 60/40 gross 7.98% / −20.1%
   (Sharpe 1.17 era). Gross-of-tax the strategy is ~7.2–7.5% — the gap IS the
   tax; B&H defers it, trend realizes it. The strategy's compensation (crash
   protection) never got tested in this window — the 2008 evidence lives in
   the proxy pool only. Say this in every EUR report.
7. **Subperiod robustness passes** both candidates: us_lean H1 +4.73%/−18.9%
   (GFC era; 60/40 was −41%), H2 +8.53%/−21.1%; eur_lean H1 +4.11%/−18.5%,
   H2 +6.87%/−13.0%.
8. **Allocator axis re-confirms EW**: iv 5.63% / hrp 4.69% vs ew 6.56%; the
   low-vol variants only buy 1–2pp of MDD. EW stays default.

---
## 2026-07-12 — Port fidelity gate PASSED exact (both policies); two xgb-hrp flaws discovered en route

**Gate.** bonpere executor fed xgb-hrp's exact ma200 selection panel, identical price
caches (copied parquet), quarterly/0.20/ew, 2007→2026-07-12: **every metric reproduces
xgb-hrp's compare table to the last displayed digit** on BOTH policies — flip_only
(+4.03% / 0.51 / −26.85% / 197.4% / 34.55% / 12.4 tr-yr) and drift_band (+2.44% / 0.38 /
−32.35% / 85.4% / 15.58% / 3.0). Selection logic separately proven identical: 0
disagreements on all 50,990 shared (symbol,date) rows. Port validated end-to-end;
174 unit tests green.

**Discovery 1 — xgb-hrp's ma200 baseline was coverage-handicapped.** Its price rules
rode on the XGB forecast panel, so each asset only became selectable after the
walk-forward warm-up: AGG 2009, GLD 2010, DBC 2011-07, HYG/SPTL 2012-07, **SPBO
2016-07**. 7,930 (symbol,date) rows missing vs the pure-price panel — including bond/
gold sleeves through the 2008 crash. bonpere's full-coverage MA200 (the correct rule):
+4.53% CAGR / −25.09% MDD / 13.7 tr-yr vs 4.03/−26.85/12.4 handicapped. All xgb-hrp
ma200/hybrid table rows carry this artifact.

**Discovery 2 — xgb-hrp merge regression.** Commit 9aed15b (pro-rata cash-constrained
fills) was silently reverted by merge 5937071 (flip_only branch cut from a pre-9aed15b
base; merge took the branch side of executor.py wholesale). HEAD is sequential-fill
again; the flip_only MEMORY entry's "baseline reproduces the sweep byte-exactly
(6.64%)" validation was actually evidence of the regression (9aed15b logs 5.21% with
pro-rata). Fix-task chip filed for xgb-hrp. bonpere port pins the sequential behavior
(that is what produced the fidelity targets); pro-rata lands next as an explicit
config switch (fill_mode) so the gate stays reproducible and the artifact is sweepable.

---

## 2026-07-12 — EUR UCITS universe verified on Yahoo; IBCQ→IBCS swap

Probed all candidate tickers (yfinance, auto-adjusted, from 2005): **all
EUR-quoted, no dead tickers.** First dates: XEON.DE **2008-01** (cash leg
usable from 2008), EXSA/EXXY/IBCS 2008-01, IQQP 2008-12, IBCL 2009-01, EUNH
2009-04, EUNL 2009-09, EUNM 2009-10, 4GLD 2009-11, SXR8 **2010-05** (latest).
Max intra-series gap 6 days everywhere (holiday clusters, benign).

- **IBCQ.DE (EUR IG corp) only starts 2013-06 → replaced by IBCS.DE (2008-01)**
  in both eur pools.
- IS3N.DE (EM IMI) starts 2014 — stays a fallback; EUNM.DE (2009-10) is the EM
  sleeve.
- Pool start 2010-01-01 stands; MA200 warm-up means late-inception sleeves
  (SXR8 mid-2011) phase in — same late-inception pattern as SPBO (2011) in the
  us_proxy pool, so the pipeline already has precedent for it.

## 2026-07-12 — Project founded (port of xgb-hrp verdicts)

Inherited verdicts that define this project (see xgb-hrp MEMORY.md 2026-07-07
→ 2026-07-12 for the underlying tables): trend > regime structurally (XGB/JM
retired); tax churn is the binding constraint (flip_only + monthly + wide band);
EW ≥ HRP for return; no daily risk monitor. Honest target from that evidence:
**≈ 60/40 CAGR net of PFU at ~half its MDD, ≤ ~8 trades/yr.** Fidelity gate for
the port: bonpere on us_proxy with quarterly/0.20/ew/flip_only/ma200 must
reproduce xgb-hrp's ma200 row (+4.03% CAGR, −26.85% MDD, 34.55% tax drag,
12.4 trades/yr) from the same cached prices.
