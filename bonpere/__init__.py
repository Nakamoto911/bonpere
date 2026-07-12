"""bonpere — tax-first multi-asset trend system for a French CTO investor.

Layers (SPEC.md):
    signals   — per-asset long/flat trend rules (MA200, MA200+ADX, dual momentum)
    allocator — sizing of the risk-on sleeve (EW default, inverse-vol, HRP variant)
    executor  — tax-aware execution (flip_only, AVCO/PMP, PFU, loss carryforward)

Ported from the xgb-hrp project; the XGB/JM regime layer is retired
(trend beats regime structurally — see xgb-hrp MEMORY.md 2026-07-07/12).
"""

__version__ = "0.1.0"
