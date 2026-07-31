# Agent Handoff — Trading Costs from OHLCV

> **Paste this into a coding agent about to backtest an equity strategy.** Written to be read cold.
> Full method in `README.md`.

---

## The model

```
cost_bps = max(base_spread(ADV) × vol_mult, tick_floor) × EFFECTIVE_RATIO × scale
```

A smooth curve of spread vs dollar ADV, anchored by data below $10M and by observable market
structure above $100M, scaled by a bounded volatility multiplier, floored at one tick.

```python
from cost_model import fit_cost_model, prepare_features, annual_borrow_bps

feats = prepare_features(panel)        # dollar_adv, sigma_20, sigma_ref, price
model = fit_cost_model(feats)          # calibrates the illiquid anchors, builds the curve
panel = model.add_cost_column(feats)   # adds `round_trip_cost_bps`
```

Needs `ticker, date, open, high, low, close, volume`. Strongly preferred: `dollar_volume` (raw
close × volume) and `nominal_close` (the actual traded price). Requires `pip install bidask`.

---

## Do not use a spread estimator as your cost

Every published OHLC estimator infers the spread from **bar geometry** — the idea that a bar is
wider than the stock's true movement because buys print at the ask and sells at the bid.

**That fails whenever the stock actually moved.** Apple, 15 June 2022: the day's high-low range was
**$5.08** and the real spread was **~1 cent**. The spread is 0.2% of the range. An estimator looking
for it there finds volatility instead.

This bites hardest if your model selects volatile names — it will systematically overcharge exactly
the trades you make.

**Diagnostic before trusting any estimator:** run it on a megacap. A $1B-ADV stock costs 1–2 bp
round-trip. If your estimator says 50 bp, it is measuring volatility.

| | claims for a >$500M-ADV megacap | corr with liquidity | corr with volatility |
|---|---|---|---|
| Corwin–Schultz | **52 bp** | **−0.002** | +0.580 |
| EDGE | **53 bp** | −0.420 | +0.446 |
| reality | ~1–2 bp | | |

**Corwin–Schultz: do not use at any liquidity level.** Its correlation with liquidity is
essentially zero. Once volatility is partialled out, the entire ADV spectrum separates by 18 bp.

**EDGE (Ardia, Guidotti & Kroencke 2024): genuinely better, usable below ~$5M ADV.** It has real
liquidity signal — but only in the illiquid tail. Correlation with liquidity *within* each bucket:

```
<$5M      -0.402   ← resolving
$5-20M    -0.021
$20-50M   -0.019   ← flat from here up; the number is ~30% of daily
$100-200M +0.002     volatility, i.e. a noise floor
>$500M    +0.094
```

Use it **in aggregate only**, to calibrate anchors from millions of observations. Never as a
per-name, per-day cost.

---

## The seven steps

| step | what |
|---|---|
| 1 | per (ticker, date): 21-day median dollar ADV, 20-day return volatility, same-ADV-decile peer volatility. **All windows shifted one day** |
| 2 | EDGE calibrates anchors below $10M ADV (median per bucket, geometric-mean ADV as x) |
| 3 | fixed anchors: 20 / 8 / 4 / 2 bp at $100M / $500M / $2B / $10B |
| 4 | log-linear interpolation of log(spread) vs log(ADV) between all anchors; flat beyond the ends |
| 5 | × `clip(σ / σ_peer, 0.75, 2.5)` |
| 6 | floor at one tick: `100 bp × $0.01 / price` |
| 7 | × 0.85 effective ratio |

Worked example:

```
AMD    $89.30   ADV $11,243M     curve 2.0 → vol ×1.60 → 3.2 → tick n/a → ×0.85 →  2.7 bp
BROS   $34.17   ADV $57.8M       curve 25.9 → vol ×2.04 → 52.9 → tick n/a → ×0.85 → 45.0 bp
UNL    $24.01   ADV $2.8M        curve 76.6 → vol ×1.39 → 106.7 → tick n/a → ×0.85 → 90.7 bp
```

**Charge the full round-trip once, on the entry day.** Annual drag = `mean_cost × (252 / holding_days)`.
A 20-day hold turns 12.6×/yr, so 25 bp ≈ 3.1%/yr. **A 5-day hold turns 50×/yr and the same 25 bp
becomes 12.5%/yr** — short holding periods are where cost assumptions decide outcomes.

---

## Assumptions — challenge these first

| assumption | value | notes |
|---|---|---|
| **effective ratio** | **0.85** | **highest-leverage number in the model — it scales everything.** Published effective/quoted ratios run 0.5–0.8, but those assume executions that capture price improvement (midpoint pegs, hidden liquidity, resting limits). Market-on-open enters an auction with one clearing price and none of those, so this is set above the published range. Lower it only if your execution can actually capture improvement. |
| vol multiplier bounds | 0.75–2.5× | volatile names really do trade wider; the bound is what stops volatility taking over the estimate |
| EDGE ceiling | $10M ADV | measured, not assumed |
| liquid anchors | 20/8/4/2 bp | observable market structure |
| ADV | 21-day **median** of raw dollar volume | median so one block-trade day doesn't move the tier |
| market impact | **not modelled** | assumes orders small relative to ADV |

⚠️ **Two price fields, two jobs.** If your `close` is back-adjusted (most vendor "adjusted close"
is): use it for **returns and volatility** (the adjustment cancels in a ratio), but use the
**nominal traded price** for the **tick floor**. A back-adjusted 2003 Apple reads $0.22 against a
real $14.80 and would get a 454 bp floor instead of 6.8 bp.

---

## Resulting cost (US equities, 2003–2026)

| ADV bucket | p25 | median | p75 |
|---|---|---|---|
| <$5M | 51 | **69** | 113 |
| $5–20M | 41 | **50** | 72 |
| $20–50M | 24 | **30** | 42 |
| $50–100M | 16 | **20** | 28 |
| $100–200M | 12 | **14** | 20 |
| $200–500M | 7 | **9** | 13 |
| >$500M | 4 | **5** | 7 |

---

## If you are shorting

**`short return = −(long return)` is correct arithmetic.** Short at $100, cover at $90, keep $10 =
+10% while the stock returned −10%. It correctly handles dividends owed to the lender (if your
returns come from adjusted close), unlimited loss, and spread on both crossings.

**Expect the short leg to cost more.** A ranking model's worst-scored names skew smaller, cheaper
and more distressed.

### Borrow is a separate cost, and you cannot estimate it

| | spread | borrow |
|---|---|---|
| accrues with | **turnover** | **time** |
| from price data? | yes, within limits | **no** |
| treatment | modelled | **swept** |

```python
annual_borrow_bps(rate=0.08, short_weight=0.5)   # → 400 bp/yr
```

| borrow rate | dollar-neutral (50% short) | 80/20 tilt (20% short) |
|---|---|---|
| 0%/yr | 0 bp | 0 bp |
| 3%/yr | 150 bp | 60 bp |
| **8%/yr** | **400 bp** | **160 bp** |
| 15%/yr | 750 bp | 300 bp |

**It usually dominates** — at 8%/yr a dollar-neutral book pays 400 bp/yr, more than all spread cost
combined at a 20-day hold.

**Drag scales linearly with the short weight**, so a net-long tilt is materially more robust to an
input nobody can verify. That is an argument from robustness, independent of which backtests better.

**The error is adverse where it is largest** — the short leg selects the worst-scored names, which
are exactly the crowded, distressed, hard-to-borrow population where a flat rate is least
trustworthy.

**Not modelled, all adverse:** locate availability, recall risk, and Rule 201 (after a 10% intraday
fall, shorting is restricted to at-or-above the bid for that day and the next — exactly when a
reversal model wants to enter). The one omission that helps: interest earned on short proceeds,
negligible at zero rates, material from 2022.

**Treat any long-short backtest as an upper bound.**

---

## Checklist

1. Sanity-check any estimator on a megacap — above ~5 bp means it is measuring volatility.
2. Use a liquidity-anchored curve; charge the round-trip once, on entry.
3. Use the nominal price for the tick floor, adjusted close for returns.
4. Verify every rolling feature is shifted — no same-day data.
5. Price the short leg separately; sweep borrow rather than assuming it.
6. Compute capacity from the entry auction, not from ADV.
7. State what is not modelled: impact, commissions, locate, recall, Rule 201.

## Known gaps

- **No anchor between $7M and $100M.** If you trade in that range, your costs are interpolated
  between two distant points. Closing it needs broker TCA or published effective-spread data.
- **The EDGE anchors are flat** (80 → 75 → 70 bp across a 4.4× ADV range) — even where the
  estimator works it compresses differences.
- **No market impact, commissions, or fees.**
