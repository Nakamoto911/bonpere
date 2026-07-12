# Project research log — bonpere

Durable findings and decisions that aren't recoverable from the code or git
history. Newest first. Same convention as xgb-hrp: keep entries short; link to
the scripts/commits that produced them.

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
