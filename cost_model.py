"""
cost_model.py — round-trip transaction cost for a daily OHLCV equity panel.

Cost is a smooth, monotonically decreasing curve of spread vs dollar ADV, scaled by a per-name
volatility multiplier, floored at one tick, and haircut to an effective spread:

    cost_bps = max(base_spread(ADV) * vol_mult, tick_floor) * EFFECTIVE_RATIO * scale

The curve is anchored by EDGE spread estimates below $10M ADV and by observable market structure
above $100M. See README.md for the full reasoning; the short version is in ASSUMPTIONS below.

Usage
-----
    model = fit_cost_model(panel)          # calibrates the illiquid anchors from the panel
    panel = model.add_cost_column(panel)   # adds `round_trip_cost_bps`

    model.cost_bps(dollar_adv, sigma_20, sigma_ref, price)   # vectorized, for direct use
    annual_borrow_bps(0.08, short_weight=0.5)                # short-side borrow, separate
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

# ── ASSUMPTIONS ───────────────────────────────────────────────────────────────────────────────
# Every number here is an assumption, not a measurement. They are collected in one place so they
# can be challenged, and each carries the reason it holds the value it does.

EFFECTIVE_RATIO = 0.85
# Fraction of the quoted spread actually paid. Published effective/quoted ratios for US equities
# run roughly 0.5-0.8, but those reflect execution styles that can capture price improvement:
# midpoint pegs, hidden liquidity, resting limit orders. This strategy enters market-on-open, and
# an auction has a single clearing price with none of those mechanisms available. 0.85 is set
# deliberately above the published range to reflect that.

VOL_MULT_LO, VOL_MULT_HI = 0.75, 2.5
# Bounds on the volatility multiplier. Volatile names genuinely do trade wider, so the effect is
# real and worth capturing — but letting volatility drive the estimate without a bound is exactly
# how Corwin-Schultz fails. Bounding it keeps the liquidity curve in control of the answer.

EDGE_MAX_ADV = 10e6
# EDGE is only used to calibrate below this. Measured on this panel, EDGE resolves liquidity
# inside the sub-$5M bucket (corr with log-ADV -0.40) and stops entirely above it (-0.02 to +0.09).

LIQUID_ANCHORS = [(100e6, 20.0), (500e6, 8.0), (2e9, 4.0), (10e9, 2.0)]
# Quoted round-trip spread at the liquid end, in bp. Not estimated from the panel — no OHLC
# estimator can resolve a 1bp spread from daily bars. These reflect observable market structure.

TICK = 0.01                     # US equities, post-decimalisation
ADV_WINDOW, ADV_MIN_PERIODS = 21, 15
SIGMA_WINDOW = 20
EDGE_WINDOW = 21                # monthly EDGE estimation window
EDGE_BUCKETS = [(1e6, 2.5e6), (2.5e6, 5e6), (5e6, 10e6)]


# ── Step 1: per-row inputs ────────────────────────────────────────────────────────────────────
def prepare_features(panel: pd.DataFrame, price_col: str | None = None) -> pd.DataFrame:
    """Add dollar_adv, sigma_20, sigma_ref and the price used for the tick floor.

    All trailing windows are shifted one day, so a value on date t uses only data before t.

    Two columns need care on an adjusted panel:
      dollar_volume  must be raw close x volume. On an adjusted panel `close * volume` is not
                     notional dollars, because close carries the dividend adjustment and volume
                     does not. A pre-computed raw column is used when available.
      price          the tick floor is a real-world constraint, so it needs the price the stock
                     actually traded at. `nominal_close` is preferred over an adjusted close.
    """
    p = panel.sort_values(["ticker", "date"]).reset_index(drop=True).copy()
    tick = p["ticker"]

    if "dollar_volume" in p.columns:
        dv = p["dollar_volume"]
    else:
        warnings.warn("no `dollar_volume` column; falling back to close*volume, which is not "
                      "notional dollars if `close` is back-adjusted")
        dv = p["close"] * p["volume"]

    p["dollar_adv"] = (dv.groupby(tick).shift(1).groupby(tick)
                         .rolling(ADV_WINDOW, min_periods=ADV_MIN_PERIODS)
                         .median().reset_index(level=0, drop=True))

    logret = np.log(p["close"]).groupby(tick).diff()
    p["sigma_20"] = (logret.groupby(tick).shift(1).groupby(tick)
                           .rolling(SIGMA_WINDOW, min_periods=SIGMA_WINDOW // 2)
                           .std().reset_index(level=0, drop=True))

    # Reference volatility: the median among names of similar liquidity on the same date, so the
    # multiplier measures "volatile for its liquidity tier" rather than "volatile in absolute terms".
    ok = p["dollar_adv"].notna() & p["sigma_20"].notna()
    dec = pd.Series(np.nan, index=p.index)
    dec.loc[ok] = (p.loc[ok].groupby("date")["dollar_adv"]
                     .transform(lambda s: pd.qcut(s.rank(method="first"), 10,
                                                  labels=False, duplicates="drop")))
    p["adv_decile"] = dec
    p["sigma_ref"] = p.groupby(["date", "adv_decile"])["sigma_20"].transform("median")

    if price_col is None:
        price_col = "nominal_close" if "nominal_close" in p.columns else "close"
        if price_col == "close":
            warnings.warn("no `nominal_close` column; the tick floor will use the adjusted close. "
                          "If that series is back-adjusted the floor will be wrong.")
    p["price"] = p[price_col]
    return p


# ── Step 2: calibrate the illiquid anchors ────────────────────────────────────────────────────
def calibrate_edge_anchors(panel: pd.DataFrame, verbose: bool = True) -> pd.DataFrame:
    """Median EDGE spread per illiquid ADV bucket.

    Used in aggregate only. A per-name-per-day EDGE value is far too noisy to charge a trade with;
    a median over ~2M observations per bucket is a reasonable anchor.
    """
    try:
        from bidask import edge_rolling
    except ImportError as e:
        raise ImportError("pip install bidask") from e

    p = panel if "dollar_adv" in panel.columns else prepare_features(panel)
    need = p["dollar_adv"].notna() & (p["dollar_adv"] < EDGE_MAX_ADV)
    tickers = p.loc[need, "ticker"].unique()
    if verbose:
        print(f"calibrating EDGE on {need.sum():,} stock-days below ${EDGE_MAX_ADV/1e6:.0f}M ADV "
              f"({len(tickers):,} tickers)")

    est = np.full(len(p), np.nan)
    for _, g in p[p["ticker"].isin(tickers)].groupby("ticker", sort=False):
        if len(g) < EDGE_WINDOW:
            continue
        try:
            est[g.index.to_numpy()] = np.asarray(
                edge_rolling(df=g[["open", "high", "low", "close"]],
                             window=EDGE_WINDOW, min_periods=EDGE_WINDOW), dtype=float)
        except Exception:
            continue
    p = p.assign(edge=est)

    rows = []
    for lo, hi in EDGE_BUCKETS:
        m = need & (p["dollar_adv"] >= lo) & (p["dollar_adv"] < hi) & np.isfinite(p["edge"])
        if m.sum() < 500:
            continue
        rows.append({
            "adv": float(np.exp(np.log(p.loc[m, "dollar_adv"]).mean())),   # geometric mean
            "spread_bps": float(np.median(p.loc[m, "edge"].clip(lower=0)) * 1e4),
            "n_obs": int(m.sum()),
            "source": f"EDGE ${lo/1e6:g}-{hi/1e6:g}M",
        })

    out = pd.DataFrame(rows)
    if verbose and len(out):
        print("\nEDGE calibration, median spread per bucket:")
        print(out.assign(adv=out.adv.map(lambda v: f"${v/1e6:.2f}M"),
                         spread_bps=out.spread_bps.round(1),
                         n_obs=out.n_obs.map("{:,}".format)).to_string(index=False))
    return out


# ── Steps 4-7: the model ──────────────────────────────────────────────────────────────────────
@dataclass
class CostModel:
    """Round-trip cost from dollar ADV, volatility and price.

    `scale` multiplies every cost, for stress runs. It defaults to 1.0 and is not used otherwise.
    """
    anchors: pd.DataFrame
    effective_ratio: float = EFFECTIVE_RATIO
    scale: float = 1.0
    _log_adv: np.ndarray = field(init=False, repr=False)
    _log_spread: np.ndarray = field(init=False, repr=False)

    def __post_init__(self):
        a = self.anchors.sort_values("adv")
        self._log_adv = np.log(a["adv"].to_numpy(float))
        self._log_spread = np.log(a["spread_bps"].to_numpy(float))
        if not np.all(np.diff(self._log_spread) <= 1e-9):
            warnings.warn("anchors are not monotone in ADV; the curve will not be monotone")

    def base_spread_bps(self, dollar_adv):
        """Step 4. Log-linear interpolation between anchors; flat beyond the end anchors."""
        adv = np.asarray(dollar_adv, dtype=float)
        with np.errstate(divide="ignore", invalid="ignore"):
            x = np.log(np.where(adv > 0, adv, np.nan))
        return np.exp(np.interp(x, self._log_adv, self._log_spread))

    def cost_bps(self, dollar_adv, sigma_20, sigma_ref, price):
        """Steps 4-7. Returns round-trip cost in bp; NaN where ADV is unknown (untradeable)."""
        adv = np.asarray(dollar_adv, float)
        px = np.asarray(price, float)

        base = self.base_spread_bps(adv)

        with np.errstate(divide="ignore", invalid="ignore"):          # step 5
            mult = np.clip(np.asarray(sigma_20, float) / np.asarray(sigma_ref, float),
                           VOL_MULT_LO, VOL_MULT_HI)
        quoted = base * np.where(np.isfinite(mult), mult, 1.0)

        with np.errstate(divide="ignore", invalid="ignore"):          # step 6
            tick_floor = 1e4 * TICK / px
        quoted = np.maximum(quoted, np.where(np.isfinite(tick_floor), tick_floor, 0.0))

        cost = quoted * self.effective_ratio * self.scale              # step 7
        return np.where(np.isfinite(adv), cost, np.nan)

    def add_cost_column(self, panel: pd.DataFrame) -> pd.DataFrame:
        p = (panel if "dollar_adv" in panel.columns else prepare_features(panel)).copy()
        p["round_trip_cost_bps"] = self.cost_bps(p["dollar_adv"], p["sigma_20"],
                                                 p["sigma_ref"], p["price"])
        return p


def fit_cost_model(panel: pd.DataFrame, verbose: bool = True, scale: float = 1.0) -> CostModel:
    """Calibrate the illiquid anchors from the panel and combine with the fixed liquid anchors."""
    edge = calibrate_edge_anchors(panel, verbose=verbose)
    fixed = pd.DataFrame([{"adv": a, "spread_bps": s, "n_obs": np.nan, "source": "fixed"}
                          for a, s in LIQUID_ANCHORS])
    anchors = (pd.concat([edge, fixed], ignore_index=True)
                 .sort_values("adv").reset_index(drop=True))

    # A later anchor may never be more expensive than an earlier one.
    anchors["spread_bps"] = np.minimum.accumulate(anchors["spread_bps"].to_numpy(float))

    if verbose:
        print("\nanchor set:")
        print(anchors.assign(adv=anchors.adv.map(lambda v: f"${v/1e6:,.2f}M"),
                             spread_bps=anchors.spread_bps.round(1),
                             n_obs=anchors.n_obs.map(
                                 lambda v: "-" if pd.isna(v) else f"{int(v):,}")
                             ).to_string(index=False))
    return CostModel(anchors=anchors, scale=scale)


# ── short-side borrow ─────────────────────────────────────────────────────────────────────────
# Borrow is a separate cost with a different character: it accrues with TIME rather than with
# turnover, and it cannot be estimated from OHLCV at all — there is no stock-loan data in a price
# panel. It is a parameter to be swept, never a measurement.
BORROW_SCENARIOS = [0.0, 0.03, 0.08, 0.15]      # annual rates to report across


def annual_borrow_bps(rate: float, short_weight: float = 0.5) -> float:
    """Annual drag in bp from borrowing the short leg.

    `short_weight` is the fraction of capital held short: 0.5 for a dollar-neutral book, 0.2 for
    an 80/20 net-long tilt. The drag scales linearly with it, which is why a tilted book is far
    less exposed to an assumption nobody can verify.
    """
    return rate * short_weight * 1e4


def annual_spread_bps(mean_cost_bps: float, holding_days: int) -> float:
    """Annual drag in bp from crossing the spread, at a given holding period."""
    return mean_cost_bps * (252.0 / holding_days)


# ── reporting ─────────────────────────────────────────────────────────────────────────────────
PALETTE = {"blue": "#0072B2", "verm": "#D55E00", "green": "#009E73",
           "ink": "#1a1d21", "muted": "#8a9199"}


def plot_curve(model: CostModel, path: str | None = None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    c = PALETTE
    adv = np.logspace(6, 10.1, 400)
    fig, ax = plt.subplots(figsize=(9, 5), dpi=120)
    ax.plot(adv, model.base_spread_bps(adv), lw=2.2, color=c["blue"],
            label="quoted spread (the curve)")
    ax.plot(adv, model.base_spread_bps(adv) * model.effective_ratio, lw=2.2,
            color=c["verm"], ls="--",
            label=f"round-trip cost (x{model.effective_ratio:g} effective)")

    a = model.anchors
    is_edge = a["source"].str.startswith("EDGE")
    ax.scatter(a.loc[is_edge, "adv"], a.loc[is_edge, "spread_bps"], s=55, zorder=5,
               color=c["ink"], marker="o", label="EDGE-calibrated anchor")
    ax.scatter(a.loc[~is_edge, "adv"], a.loc[~is_edge, "spread_bps"], s=60, zorder=5,
               color=c["ink"], marker="s", label="fixed anchor")
    for _, r in a.iterrows():
        ax.annotate(f"{r.spread_bps:.0f}", (r.adv, r.spread_bps), xytext=(6, 7),
                    textcoords="offset points", fontsize=8.5, color=c["ink"])

    # \$ escapes: matplotlib reads a bare $ as the start of mathtext
    ax.axvspan(7.08e6, 100e6, color="#E69F00", alpha=0.13, zorder=0)
    ax.annotate("no anchor between \\$7M and \\$100M —\nthis stretch is interpolated",
                (2.7e7, 55), fontsize=8.5, color="#8a6d1f", ha="center", fontweight="600")

    ax.set_xscale("log"); ax.set_yscale("log")
    ax.set_xlabel("dollar ADV"); ax.set_ylabel("round-trip, bp")
    ax.set_title("Calibrated cost curve", loc="left", fontsize=12,
                 color=c["ink"], fontweight="600")
    ax.grid(alpha=0.3, which="both"); ax.set_axisbelow(True)
    ax.legend(frameon=False, fontsize=9, loc="upper right")
    ax.set_xticks([1e6, 1e7, 1e8, 1e9, 1e10])
    ax.set_xticklabels(["$1M", "$10M", "$100M", "$1B", "$10B"])
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    plt.tight_layout()
    if path:
        plt.savefig(path)
        print(f"\nwrote {path}")
    return fig


def sanity_checks(model: CostModel, verbose: bool = True) -> bool:
    """Assertions the curve must satisfy. A failure means the calibration is wrong."""
    base = model.base_spread_bps(np.logspace(6, 10, 200))
    med = 1.0                                        # sigma_20 == sigma_ref, multiplier 1.0
    r = model.effective_ratio

    c500 = float(model.cost_bps(500e6, med, med, 100.0))
    c3m = float(model.cost_bps(3e6, med, med, 20.0))
    c2 = float(model.cost_bps(5e9, med, med, 2.00))
    tick_2dollar = 1e4 * TICK / 2.00 * r             # what the floor alone implies

    checks = [
        ("curve monotone non-increasing in ADV", bool(np.all(np.diff(base) <= 1e-9)), ""),
        (f"$500M ADV, median vol, $100 stock in [4, {20*r:.1f}] bp",
         4 <= c500 <= 20 * r + 1e-9, f"{c500:.2f} bp"),
        ("$3M ADV in [50, 200] bp", 50 <= c3m <= 200, f"{c3m:.1f} bp"),
        (f"$2.00 stock never below {tick_2dollar:.1f} bp (tick floor)",
         c2 >= tick_2dollar - 1e-6, f"{c2:.1f} bp"),
    ]
    if verbose:
        print("\nsanity checks")
        for name, ok, detail in checks:
            print(f"  {'pass' if ok else 'FAIL'}  {name:<52}{detail}")
    return all(ok for _, ok, _ in checks)


def _main():
    import os
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    host = os.path.join(here, "..", "v11")          # host project supplies the panel loader
    sys.path.insert(0, host)
    os.chdir(host)
    import sc_scan
    import sc_universe_v11 as u11

    panel = sc_scan.load_scan_panel(columns=["open", "high", "low", "close", "volume",
                                             "dollar_volume", "bars", "clean"])
    panel = u11.attach_nominal(panel, verbose=False)
    print(f"panel {len(panel):,} rows")

    feats = prepare_features(panel)
    model = fit_cost_model(feats)
    plot_curve(model, path=os.path.join(here, "cost_curve.png"))
    ok = sanity_checks(model)
    model.anchors.to_csv(os.path.join(here, "cost_anchors.csv"), index=False)

    out = model.add_cost_column(feats)
    print("\nmedian round-trip cost by ADV bucket")
    buckets = pd.cut(out["dollar_adv"], [0, 5e6, 2e7, 5e7, 1e8, 2e8, 5e8, np.inf],
                     labels=["<$5M", "$5-20M", "$20-50M", "$50-100M",
                             "$100-200M", "$200-500M", ">$500M"])
    tab = out.groupby(buckets, observed=True)["round_trip_cost_bps"].agg(
        median="median", p25=lambda s: s.quantile(.25), p75=lambda s: s.quantile(.75), n="size")
    print(tab.round(1).to_string())

    print(f"\n{'all sanity checks pass' if ok else 'SANITY CHECKS FAILED'}")


if __name__ == "__main__":
    _main()
