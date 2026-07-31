# Transaction Cost Model

**Round-trip trading cost for a daily OHLCV equity panel, where no bid/ask data exists.**

```
cost_bps = max(base_spread(ADV) × vol_mult, tick_floor) × EFFECTIVE_RATIO × scale
```

A smooth curve of spread against dollar ADV, anchored by data at the illiquid end and by observable
market structure at the liquid end, scaled by a bounded volatility multiplier, floored at one tick,
and haircut to an effective spread.

---

## 1 · The core problem

We only have open, high, low, close and volume per day. The thing we need — the bid-ask spread — is
not in that data, so it has to be inferred.

Every published estimator infers it from **bar geometry**: the idea that a bar is wider than the
stock's true movement because buys print at the ask and sells print at the bid, so the excess width
reveals the spread.

**That reasoning fails whenever the stock actually moved during the day.** A day's high-low range is
mostly real price movement, not spread. On Apple, 15 June 2022:

| | |
|---|---|
| high − low that day | **$5.08** (a 3.8% swing) |
| actual bid-ask spread | **~1 cent** |

The spread is 0.2% of the range. Any estimator trying to read it out of that bar is looking for a
penny inside five dollars — and what it finds is volatility.

**This matters more here than in most applications**, because the strategies using this model select
volatile names. An estimator that conflates volatility with spread will systematically overcharge
exactly the trades we make.

So: estimators are used only where they demonstrably work, and the rest of the curve is pinned to
market structure we can observe directly.

---

## 2 · Assumptions

Everything below is an assumption. They are listed together so they can be challenged, and each
carries the reason it holds its value. All live in one block at the top of `cost_model.py`.

| assumption | value | why |
|---|---|---|
| **Effective ratio** | **0.85** | Fraction of the quoted spread actually paid. Published effective/quoted ratios run ~0.5–0.8, but those reflect executions that can capture price improvement — midpoint pegs, hidden liquidity, resting limits. This strategy enters **market-on-open**, and an auction has one clearing price with none of those available. Set deliberately above the published range. |
| **Volatility multiplier bounds** | **0.75 – 2.5×** | Volatile names genuinely trade wider, so the effect is real. Bounding it is what stops volatility from taking over the estimate the way it does in Corwin–Schultz. |
| **EDGE ceiling** | **$10M ADV** | Above this the estimator stops resolving liquidity (§3). |
| **Liquid anchors** | 20 / 8 / 4 / 2 bp at $100M / $500M / $2B / $10B | Observable market structure. Not estimated — no OHLC estimator can resolve a 1 bp spread from daily bars. |
| **Tick size** | **$0.01** | US equities, post-decimalisation. |
| **ADV** | 21-day trailing **median** of raw dollar volume | Median so a single block-trade day doesn't move the tier. Minimum 15 valid days, else untradeable. |
| **Volatility** | 20-day trailing std of daily log returns | Compared against same-ADV-decile peers, so the multiplier means "volatile *for its liquidity tier*". |
| **Market impact** | **not modelled** | Order sizes are assumed small relative to ADV. |

⚠️ **The effective ratio is the highest-leverage number here.** It multiplies every cost in the
model. If 0.85 should be 1.0, every figure is 18% too low.

---

## 3 · Why not Corwin–Schultz, and why EDGE only below $10M

Both were tested on this panel. The diagnostic is simple: **what does the estimator say a megacap
costs?** A $14B-ADV stock has a real spread of 1–2 bp.

| | claimed cost, >$500M ADV | correlation with **liquidity** | correlation with **volatility** |
|---|---|---|---|
| Corwin–Schultz | **52 bp** | **−0.002** | +0.580 |
| EDGE | **53 bp** | −0.420 | +0.446 |
| reality | ~1–2 bp | | |

**Corwin–Schultz is not usable at any liquidity level.** Its correlation with liquidity is
essentially zero — it is a volatility estimator wearing a spread estimator's name. Grouped by ADV
it barely moves: 73 bp for microcaps, 52 bp for megacaps, and once volatility is partialled out the
entire spectrum separates by **18 bp**.

**EDGE is genuinely better and works — below about $5M ADV.** It has real liquidity signal overall
(−0.420). But that signal is not evenly distributed:

| ADV bucket | EDGE's correlation with liquidity *inside* the bucket |
|---|---|
| <$5M | **−0.402** ← resolving |
| $5–20M | −0.021 |
| $20–50M | −0.019 |
| $100–200M | +0.002 |
| >$500M | +0.094 |

Above ~$5M it stops responding to liquidity entirely and settles at roughly 30% of daily volatility
— a noise floor, not a measurement.

**The reason is signal-to-noise.** An OHLC estimator can only resolve a spread that is large
relative to the daily range. For a microcap with a 1–3% spread and a 3% daily range, the spread
leaves a visible fingerprint. For a megacap with a 0.01% spread and a 1.8% daily range, it doesn't.

So EDGE is used **in aggregate only**, to calibrate three anchors below $10M, from ~2M observations
each. Never as a per-name, per-day cost.

---

## 4 · The method, step by step

Worked example — one megacap, one name in a typical traded range, one illiquid name, all on
2022-06-15:

```
AMD          price $89.30    ADV $11,243M
  step 4  curve                2.0 bp     sits on the $10B anchor
  step 5  vol ×1.60      →     3.2 bp     σ 4.35% vs same-liquidity peers 2.71%
  step 6  tick floor 1.1 bp — not binding
  step 7  ×0.85          →     2.7 bp     ROUND-TRIP COST

BROS         price $34.17    ADV $57.8M
  step 4  curve               25.9 bp     interpolated, no anchor nearby
  step 5  vol ×2.04      →    52.9 bp     σ 6.21% vs peers 3.05% — near the 2.5 cap
  step 6  tick floor 2.9 bp — not binding
  step 7  ×0.85          →    45.0 bp     ROUND-TRIP COST

UNL          price $24.01    ADV $2.8M
  step 4  curve               76.6 bp     between EDGE anchors
  step 5  vol ×1.39      →   106.7 bp
  step 6  tick floor 4.2 bp — not binding
  step 7  ×0.85          →    90.7 bp     ROUND-TRIP COST
```

**Step 1 — inputs.** Per (ticker, date): 21-day median dollar ADV, 20-day return volatility, and
the same-decile peer volatility. Every window is shifted one day, so nothing uses same-day data.

**Step 2 — calibrate the illiquid end.** EDGE across all names below $10M ADV, monthly windows,
median per bucket, geometric-mean ADV as the x-coordinate.

**Step 3 — anchor the liquid end.** Fixed values from observable market structure.

**Step 4 — build the curve.** Log-linear interpolation of log(spread) against log(ADV) between all
seven anchors. Flat beyond the endpoints. This is what removes tier cliffs — cost varies smoothly
within a bucket instead of jumping at boundaries.

**Step 5 — volatility multiplier.** `clip(σ / σ_peer, 0.75, 2.5)`, where σ_peer is the median
volatility among same-ADV-decile names that day.

**Step 6 — tick floor.** A quoted spread cannot be narrower than one tick: `100 bp × $0.01 / price`.
⚠️ This must use the **price the stock actually traded at**, not a back-adjusted close. On an
adjusted series, 2003 Apple reads $0.22 and would get a 454 bp floor instead of 6.8 bp.

**Step 7 — effective haircut.** × 0.85.

---

## 5 · The calibrated curve

**Anchors**

| ADV | spread | source |
|---|---|---|
| $1.59M | 80.4 bp | EDGE, 2.4M obs |
| $3.55M | 75.1 bp | EDGE, 2.0M obs |
| $7.08M | 70.4 bp | EDGE, 2.1M obs |
| $100M | 20 bp | fixed |
| $500M | 8 bp | fixed |
| $2B | 4 bp | fixed |
| $10B | 2 bp | fixed |

**Resulting cost**

| ADV bucket | p25 | **median** | p75 |
|---|---|---|---|
| <$5M | 51.2 | **69.4** | 113.1 |
| $5–20M | 40.6 | **50.2** | 72.4 |
| $20–50M | 23.9 | **29.6** | 41.8 |
| $50–100M | 16.2 | **20.1** | 28.1 |
| $100–200M | 11.5 | **14.3** | 19.8 |
| $200–500M | 7.4 | **9.2** | 12.9 |
| >$500M | 4.1 | **5.0** | 7.1 |

Curve plot in `cost_curve.png`, anchor values in `cost_anchors.csv`.

---

## 6 · Short-side borrow

Borrow is a **separate cost with a different character**, and it is kept separate deliberately:

- Spread accrues with **turnover** — trade more often, pay more
- Borrow accrues with **time** — hold a short for a month, pay a month regardless of turnover
- Spread can be estimated from price data. **Borrow cannot be estimated at all** — there is no
  stock-loan data in an OHLCV panel

So borrow is a **parameter to sweep**, never a measurement:

```python
annual_borrow_bps(rate=0.08, short_weight=0.5)   # → 400 bp/yr
```

| borrow rate | dollar-neutral (50% short) | 80/20 tilt (20% short) |
|---|---|---|
| 0%/yr | 0 bp | 0 bp |
| 3%/yr | 150 bp | 60 bp |
| **8%/yr** | **400 bp** | **160 bp** |
| 15%/yr | 750 bp | 300 bp |

**Two things worth understanding:**

**It usually dominates.** At 8%/yr on a dollar-neutral book, borrow costs 400 bp/yr — more than all
spread costs combined for a 20-day holding period.

**The exposure scales linearly with how much you hold short**, which makes a net-long tilt far more
robust to an assumption nobody can verify. Moving borrow from 8% to 15% costs a dollar-neutral book
350 bp/yr and an 80/20 book 140 bp/yr.

⚠️ **The direction of the error is adverse.** The short leg of a ranking model selects its
*worst*-scored names, which skew distressed, crowded and hard to borrow — exactly the population
where borrow is most expensive and most volatile. A flat rate is least trustworthy precisely where
it is applied.

**Also not modelled, all adverse:** locate availability (you cannot always short what you want),
recall risk (the lender can force a buy-in at the worst moment), and Rule 201 (after a 10% intraday
fall, shorting is restricted to at-or-above the bid for the rest of that day and the next — exactly
when a reversal model wants to enter). The one omission that helps: interest earned on short
proceeds, negligible at zero rates but material from 2022.

**Treat any long-short backtest as an upper bound.**

---

## 7 · Known limitations

1. **The $7M–$100M stretch has no anchor**, and **cannot be given one from this data.** True spreads
   there are 20–50 bp, and the sample size an OHLC estimator needs scales as `(σ/S)⁴` — at 21 days
   it can resolve nothing below ~93 bp, and even a full-year window only reaches ~53 bp. This is a
   hard limit, not a calibration choice. For a strategy trading ADV ≥ $25M, roughly two-thirds of
   trades land in that stretch. Closing it needs broker TCA or published effective-spread data.
2. **The EDGE anchors are probably biased upward.** 80.4 → 75.1 → 70.4 bp across a 4.4× ADV range is
   implausibly flat, and simulation shows why: pooling fixes *noise* but not *bias*, and below a
   ~50 bp true spread the estimator develops a systematic floor around 36–41 bp. If the true spreads
   are nearer 100 / 70 / 45 bp, the estimator would compress them upward into exactly the pattern we
   see. The **$7.08M anchor is the most affected**, and since the interpolated middle starts there,
   costs across $7M–$100M are likely overstated. Conservative direction, but wrong.
   → derivation and simulations in **`ESTIMATORS_EXPLAINED.md`**
3. **Market impact is not modelled.** Fine for small orders; wrong for size. Note that capacity is
   usually bound by the **entry auction**, not by ADV — at 10% of a 2% opening auction you can take
   only 0.2% of ADV per name.
4. **No commissions or fees.** Add separately if they matter at your size.
5. **The effective ratio is one constant scaling everything** and is the single most consequential
   assumption in the model.

---

## 8 · Usage

```python
from cost_model import fit_cost_model, prepare_features, annual_borrow_bps

feats = prepare_features(panel)          # dollar_adv, sigma_20, sigma_ref, price
model = fit_cost_model(feats)            # calibrates EDGE anchors, builds the curve
panel = model.add_cost_column(feats)     # adds `round_trip_cost_bps`

# or directly, vectorized
cost = model.cost_bps(dollar_adv, sigma_20, sigma_ref, price)

# stress runs
model.scale = 1.5
```

Panel needs: `ticker, date, open, high, low, close, volume`. Strongly preferred:
`dollar_volume` (raw close × volume) and `nominal_close` (the actual traded price).

Requires `bidask` for the EDGE calibration: `pip install bidask`.

Run `python cost_model.py` to recalibrate, regenerate the plot, and run the assertions.

| file | what |
|---|---|
| `cost_model.py` | the model |
| **`ESTIMATORS_EXPLAINED.md`** | **why it is built this way** — how CS and EDGE work, the formulas, where each breaks, and the simulations behind every boundary in the model |
| `notebook.ipynb` | method walkthrough and visuals |
| `cost_curve.png` / `cost_anchors.csv` | calibration output |
| `AGENT_HANDOFF.md` | compressed brief for another project |
