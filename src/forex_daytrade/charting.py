"""Headless PNG Chart Snapshot generator (mplfinance) with Zones, Entry, SL, TP1, TP2."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import mplfinance as mpf
import pandas as pd

from forex_daytrade.models import Candle, EntrySetup, KeyZone


def render_setup_chart(
    *,
    candles: list[Candle],
    setup: EntrySetup,
    zones: list[KeyZone],
    output_path: Path,
    bars_to_show: int = 55,
) -> Path:
    """Render a dark-theme M5 candlestick snapshot annotated with Key Zones and Trade Levels."""
    slice_candles = candles[-bars_to_show:] if len(candles) > bars_to_show else candles
    df = pd.DataFrame(
        [
            {
                "Date": c.time.replace(tzinfo=None),
                "Open": c.open,
                "High": c.high,
                "Low": c.low,
                "Close": c.close,
                "Volume": c.volume,
            }
            for c in slice_candles
        ]
    ).set_index("Date")
    df.index = pd.DatetimeIndex(df.index)

    mc = mpf.make_marketcolors(
        up="#26a69a",
        down="#ef5350",
        edge="inherit",
        wick="inherit",
        volume="in",
    )
    style = mpf.make_mpf_style(
        base_mpf_style="nightclouds",
        marketcolors=mc,
        facecolor="#0f1419",
        figcolor="#0f1419",
        gridcolor="#1f2937",
        gridstyle="--",
    )

    hlines = dict(
        hlines=[setup.entry, setup.sl, setup.tp1, setup.tp2],
        colors=["#38bdf8", "#f43f5e", "#facc15", "#22c55e"],
        linestyle=["-", "--", ":", "-."],
        linewidths=[1.4, 1.4, 1.2, 1.4],
    )

    fig, axes = mpf.plot(
        df,
        type="candle",
        style=style,
        hlines=hlines,
        volume=False,
        figsize=(10, 5.4),
        returnfig=True,
        title=(
            f"{setup.resolved_symbol} ({setup.confirm_tf}) | {setup.side} | "
            f"{setup.pattern} | R:R 1:{setup.rr_tp2}"
        ),
        ylabel="Price",
    )

    ax = axes[0]
    # Shade active entry zone and up to 2 nearby key zones
    zones_to_draw = [setup.zone] + [z for z in zones if z != setup.zone][:2]
    for idx, z in enumerate(zones_to_draw):
        color = "#3b82f6" if z.kind in ("support", "demand") else "#f97316"
        alpha = 0.24 if idx == 0 else 0.11
        ax.axhspan(z.low, z.high, color=color, alpha=alpha, zorder=0)

    # Annotate Entry / SL / TP1 / TP2 on right margin
    x_pos = len(df) - 1
    labels = [
        (setup.entry, f" ENTRY {setup.entry:.2f}", "#38bdf8"),
        (setup.sl, f" SL {setup.sl:.2f}", "#f43f5e"),
        (setup.tp1, f" TP1(1R) {setup.tp1:.2f}", "#facc15"),
        (setup.tp2, f" TP2({setup.rr_tp2:.1f}R) {setup.tp2:.2f}", "#22c55e"),
    ]
    for price, text, col in labels:
        ax.text(
            x_pos,
            price,
            text,
            color=col,
            fontsize=8,
            fontweight="bold",
            va="center",
            ha="left",
            bbox=dict(facecolor="#0f1419", edgecolor=col, alpha=0.85, pad=1.5),
        )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(output_path, dpi=130, bbox_inches="tight", facecolor="#0f1419")
    plt.close(fig)
    return output_path
