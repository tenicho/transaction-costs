"""
make_charts.py — regenerate the six charts used in transaction-costs.md.

Writes to assets/images/research/transaction-costs/ so the folder can be copied straight into a
site. Filenames are fixed, because the markdown references them by name.

Run:  python make_charts.py
"""
from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

mpl.use("Agg")

import cost_model as cm

HERE = Path(__file__).parent
OUT = HERE / "assets" / "images" / "research" / "transaction-costs"

BLUE, VERM, GREEN, AMBER = "#0072B2", "#D55E00", "#009E73", "#E69F00"
INK, MUTED = "#1a1d21", "#8a9199"

mpl.rcParams.update({
    "figure.dpi": 150, "savefig.dpi": 150, "savefig.bbox": "tight",
    "axes.spines.top": False, "axes.spines.right": False,
    "axes.edgecolor": MUTED, "axes.labelcolor": INK, "axes.titlecolor": INK,
    "axes.titlesize": 12, "axes.titleweight": "600", "axes.titlelocation": "left",
    "axes.titlepad": 12, "axes.labelsize": 9.5,
    "xtick.color": MUTED, "ytick.color": MUTED,
    "xtick.labelsize": 9, "ytick.labelsize": 9,
    "grid.color": "#e6e9ec", "grid.linewidth": 0.8,
    "legend.frameon": False, "legend.fontsize": 9.5, "font.size": 10,
})

# Measured on the panel — see README section 3 and ESTIMATORS_EXPLAINED.
BUCKETS = pd.DataFrame({
    "bucket": ["<$5M", "$5-20M", "$20-50M", "$50-100M", "$100-200M", "$200-500M", ">$500M"],
    "cs":     [73.3, 67.6, 61.0, 55.8, 52.8, 53.2, 51.8],
    "edge":   [96.7, 63.6, 59.7, 56.0, 52.5, 52.7, 53.3],
    # correlation with liquidity INSIDE each bucket: is the estimator still resolving anything?
    "edge_resolving": [-0.402, -0.021, -0.019, -0.037, 0.002, 0.003, 0.094],
    # roughly what these buckets really cost to round-trip
    "reality": [90, 45, 28, 18, 11, 6, 2],
    # the model's output
    "p25":    [51.2, 40.6, 23.9, 16.2, 11.5, 7.4, 4.1],
    "median": [69.4, 50.2, 29.6, 20.1, 14.3, 9.2, 5.0],
    "p75":    [113.1, 72.4, 41.8, 28.1, 19.8, 12.9, 7.1],
})


def save(fig, name):
    OUT.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT / name, facecolor="white")
    plt.close(fig)
    print(f"  wrote {name}")


def main():
    model = cm.CostModel(anchors=pd.read_csv(HERE / "cost_anchors.csv"))
    b = BUCKETS
    x = np.arange(len(b))

    # ── 01 · Corwin-Schultz fails ──────────────────────────────────────────────
    fig, ax = plt.subplots(figsize=(9, 4.4))
    ax.bar(x, b.cs, 0.58, color=VERM, label="what Corwin-Schultz claims")
    ax.plot(x, b.reality, "o--", color=INK, ms=6.5, lw=1.6,
            label="roughly what it really costs")
    ax.set_xticks(x); ax.set_xticklabels(b.bucket, rotation=20, ha="right")
    ax.set_ylabel("round-trip, bp"); ax.set_xlabel("average daily dollar volume")
    ax.set_title("Corwin-Schultz barely responds to liquidity")
    ax.grid(axis="y"); ax.set_axisbelow(True); ax.legend(loc="upper right")
    ax.annotate("a $1B-a-day megacap does not cost\n52 bp to trade. It costs 1-2 bp.",
                (6, 51.8), xytext=(-18, 40), textcoords="offset points", ha="right",
                fontsize=9.5, color=VERM, fontweight="600",
                arrowprops=dict(arrowstyle="->", color=VERM, lw=1.2))
    save(fig, "01-corwin-schultz-fails.png")

    # ── 02 · EDGE resolution limit ─────────────────────────────────────────────
    fig, ax = plt.subplots(figsize=(9.5, 4.6))
    ax.bar(x, b.edge, 0.58, color=BLUE, label="what EDGE claims")
    ax.plot(x, b.reality, "o--", color=INK, ms=6.5, lw=1.6,
            label="roughly what it really costs")
    ax.set_xticks(x); ax.set_xticklabels(b.bucket, rotation=20, ha="right")
    ax.set_ylabel("round-trip, bp"); ax.set_xlabel("average daily dollar volume")
    ax.set_title("EDGE resolves the illiquid tail, then flattens into a noise floor")
    ax.grid(axis="y"); ax.set_axisbelow(True)
    ax.set_ylim(0, 122)                      # headroom so the band label clears the bar
    ax.axvspan(-0.5, 0.5, color=GREEN, alpha=0.12, zorder=0)
    ax.annotate("EDGE calibrates\nthe model here", (0, 104), ha="center",
                fontsize=9, color=GREEN, fontweight="600")

    ax2 = ax.twinx()
    ax2.plot(x, b.edge_resolving, lw=2.4, color=GREEN, marker="s", ms=5.5,
             label="is it still resolving liquidity?")
    ax2.axhline(0, color=MUTED, lw=1, ls=":")
    ax2.set_ylabel("correlation with liquidity, within bucket", color=GREEN, fontsize=9)
    ax2.tick_params(axis="y", labelcolor=GREEN, labelsize=9)
    ax2.set_ylim(-0.6, 0.32); ax2.spines["top"].set_visible(False)
    h1, l1 = ax.get_legend_handles_labels(); h2, l2 = ax2.get_legend_handles_labels()
    ax.legend(h1 + h2, l1 + l2, loc="upper center", fontsize=9)
    # the green line crossing zero makes the point; an inline label here collides with the bars,
    # so the explanation lives in the prose beneath the figure instead.
    save(fig, "02-edge-resolution-limit.png")

    # ── 03 · the calibrated curve ──────────────────────────────────────────────
    adv = np.logspace(6, 10.1, 400)
    a = model.anchors
    is_edge = a.source.str.startswith("EDGE")

    fig, ax = plt.subplots(figsize=(9.5, 5))
    ax.plot(adv, model.base_spread_bps(adv), lw=2.4, color=BLUE,
            label="quoted spread (the curve)")
    ax.plot(adv, model.base_spread_bps(adv) * model.effective_ratio, lw=2.2, ls="--",
            color=VERM, label=f"round-trip cost (x{model.effective_ratio:g})")
    ax.scatter(a.loc[is_edge, "adv"], a.loc[is_edge, "spread_bps"], s=62, zorder=5,
               color=GREEN, marker="o", label="anchored by EDGE (measured)")
    ax.scatter(a.loc[~is_edge, "adv"], a.loc[~is_edge, "spread_bps"], s=64, zorder=5,
               color=INK, marker="s", label="anchored by market structure")
    for _, r in a.iterrows():
        ax.annotate(f"{r.spread_bps:.0f}", (r.adv, r.spread_bps), xytext=(7, 7),
                    textcoords="offset points", fontsize=9, color=INK)
    ax.axvspan(7.08e6, 100e6, color=AMBER, alpha=0.14, zorder=0)
    ax.annotate("no anchor here —\nthis stretch is interpolated", (2.7e7, 3.1),
                ha="center", fontsize=9, color="#8a6d1f", fontweight="600")
    ax.set_xscale("log"); ax.set_yscale("log")
    ax.set_xlabel("average daily dollar volume"); ax.set_ylabel("round-trip, bp")
    ax.set_title("The calibrated cost curve")
    ax.grid(alpha=0.3, which="both"); ax.set_axisbelow(True)
    ax.legend(loc="upper right", fontsize=9)
    ax.set_xticks([1e6, 1e7, 1e8, 1e9, 1e10])
    ax.set_xticklabels(["$1M", "$10M", "$100M", "$1B", "$10B"])
    save(fig, "03-cost-curve.png")

    # ── 04 · volatility multiplier ─────────────────────────────────────────────
    advs = np.array([3e6, 25e6, 66.8e6, 200e6, 2e9])
    labels = ["$3M", "$25M", "$67M", "$200M", "$2B"]
    base = model.base_spread_bps(advs) * model.effective_ratio
    xi = np.arange(len(advs))

    fig, ax = plt.subplots(figsize=(9, 4.4))
    ax.bar(xi - 0.26, base * cm.VOL_MULT_LO, 0.25, color=GREEN, label="calm name (x0.75)")
    ax.bar(xi, base, 0.25, color=BLUE, label="typical for its tier (x1.0)")
    ax.bar(xi + 0.26, base * cm.VOL_MULT_HI, 0.25, color=VERM,
           label="very volatile (x2.5, the cap)")
    ax.set_xticks(xi); ax.set_xticklabels(labels)
    ax.set_xlabel("average daily dollar volume"); ax.set_ylabel("round-trip, bp")
    ax.set_title("How much volatility can move the cost, at each liquidity level")
    ax.grid(axis="y"); ax.set_axisbelow(True); ax.legend()
    save(fig, "04-volatility-multiplier.png")

    # ── 05 · resulting cost ────────────────────────────────────────────────────
    fig, ax = plt.subplots(figsize=(9, 4.4))
    ax.vlines(x, b.p25, b.p75, color=MUTED, lw=7, alpha=0.42)
    ax.plot(x, b["median"], "o", color=BLUE, ms=10, zorder=5)
    for i, r in b.iterrows():
        ax.annotate(f"{r['median']:.0f}", (i, r["median"]), xytext=(13, -3),
                    textcoords="offset points", fontsize=9.5, color=INK, fontweight="600")
    ax.set_xticks(x); ax.set_xticklabels(b.bucket, rotation=20, ha="right")
    ax.set_ylabel("round-trip, bp"); ax.set_yscale("log")
    ax.set_xlabel("average daily dollar volume")
    ax.set_title("What the model charges: median, with the middle 50% shaded")
    ax.grid(axis="y", which="both"); ax.set_axisbelow(True)
    save(fig, "05-cost-by-liquidity.png")

    # ── 06 · borrow sensitivity ────────────────────────────────────────────────
    rates = np.linspace(0, 0.20, 80)
    spread_drag = cm.annual_spread_bps(mean_cost_bps=25, holding_days=20)

    fig, ax = plt.subplots(figsize=(9, 4.4))
    for w, col, lab in [(0.5, VERM, "dollar-neutral (50% short)"),
                        (0.2, BLUE, "80/20 net-long tilt (20% short)")]:
        ax.plot(rates * 100, [cm.annual_borrow_bps(r, w) for r in rates], lw=2.4,
                color=col, label=lab)
    ax.axhline(spread_drag, color=MUTED, lw=1.4, ls="--")
    ax.annotate(f"all spread cost combined ({spread_drag:.0f} bp/yr)",
                (0.3, spread_drag), xytext=(0, 8), textcoords="offset points",
                fontsize=9, color=MUTED)
    ax.axvline(8, color=MUTED, lw=1, ls=":")
    for w, col in [(0.5, VERM), (0.2, BLUE)]:
        v = cm.annual_borrow_bps(0.08, w)
        ax.plot([8], [v], "o", color=col, ms=8.5)
        ax.annotate(f"{v:.0f} bp", (8, v), xytext=(10, -3), textcoords="offset points",
                    fontsize=10, color=col, fontweight="600")
    ax.set_xlabel("assumed borrow rate (%/yr)"); ax.set_ylabel("annual drag, bp")
    ax.set_title("Borrow cost dominates, and scales with how much you hold short")
    ax.grid(axis="y"); ax.set_axisbelow(True); ax.legend(loc="upper left")
    save(fig, "06-borrow-sensitivity.png")

    print(f"\nall six written to {OUT}")


if __name__ == "__main__":
    main()
