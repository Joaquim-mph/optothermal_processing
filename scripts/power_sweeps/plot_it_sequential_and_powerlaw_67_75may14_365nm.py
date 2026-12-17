"""
Composite 3-panel figure for Alisson67 (hBN) and Alisson75 (Biotite), 365 nm.

Same figures as plot_it_sequential_and_powerlaw_67_75_365nm.py, but the
Alisson75 (Biotite) data comes from the 2026-05-14 run (seq 89-92, Vg = -0.5 V)
instead of 2025-09-12, and the power-law panel is restricted to negative Vg
(holes) for both chips: 67 at Vg = -0.4 V and 75 at Vg = -0.5 V.

Left column (two stacked panels, shared x):
    Sequential raw It traces (4 segments stitched end-to-end) at negative Vg
    (holes), one material per panel. Biotite (chip 75) on top, hBN (chip 67)
    on bottom. No overlay inset.

Right panel:
    |Δi_corrected| vs LED power on a semilog-y axis with independent power-law
    fits, for holes (negative Vg) of both materials. γ is the power-law
    exponent (|Δi| ∝ P^γ).

Every figure whose x axis is power is also emitted in an ``_irradiance``
variant, where the x axis is the beam irradiance Phi = P_LED / A_beam
(mW/cm^2) instead of raw LED power in uW; the shaded LED-on annotations stay in
uW in both variants. The 1x2 corrected-overlay figure, whose power appears only
in its shared legend, gets the same pair of variants (legend in uW or in
mW/cm^2).

Selection and correction logic come from
scripts/power_sweeps/plot_corrected_deltai_vs_power_67_75_vg_365nm.py.

Figure layout: 40x20 overall; each sequential panel 20x10, power-law 20x20.

Run from repo root:
    python scripts/power_sweeps/plot_it_sequential_and_powerlaw_67_75may14_365nm.py
"""

from __future__ import annotations

from pathlib import Path

import matplotlib as mpl
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
import polars as pl
from matplotlib.lines import Line2D
from matplotlib.transforms import blended_transform_factory

from src.core.utils import read_measurement_parquet
from src.derived.algorithms.stretched_exponential import (
    fit_stretched_exponential,
    stretched_exponential,
)
from src.derived.extractors.corrected_delta_i_extractor import CorrectedDeltaIExtractor
from src.plotting.shared.config import PlotConfig
from src.plotting.shared.styles import set_plot_style

# Drift-fit window. FIT_T_START was scanned over 10/20/30/40/50 s against the
# flatness of the drift-corrected trace before illumination. The binding case is
# the chip-75 6 uW trace (seq 89), which is still charging at t = 60 s. A [50, 60]
# window is the flattest immediately before turn-on (slope ~1e-4 uA/s over
# [50, 60] s vs -0.09 at 20 s), at the cost of a larger excursion early in the
# record, where the fit is extrapolated far outside its window.
FIT_T_START = 50.0
FIT_T_END = 60.0
EVAL_T_PRE = 60.0
EVAL_T_POST = 120.0
WAVELENGTH_NM = 365.0

# Power-law fit lines. Dash lengths are in points and get scaled by the line
# width, so they are set explicitly to stay visible on these 20-inch panels.
FIT_LINESTYLE = (0, (3.0, 1.5))
FIT_LINEWIDTH = 3.5
# Raw It traces in the sequential panels.
TRACE_LINEWIDTH = 3.0
# Filled round markers for the measured points (main panel / inset).
MARKER = "o"
MARKER_SIZE = 26.0
INSET_MARKER_SIZE = 18.0
INSET_FIT_LINEWIDTH = 3.0

# Publication convention: legend font sits 2 pt above the theme size
# (prism_rain legend.fontsize = 30 pt).
LEGEND_FONTSIZE = 32.0

# Beam spot area used to convert LED power into irradiance
# (Phi = P_LED / A_beam). Same value as
# scripts/power_sweeps/plot_photoresponse_vs_power_semilogy_2026-05-14.py.
BEAM_AREA_UM2 = 1.2e5
_BEAM_AREA_M2 = BEAM_AREA_UM2 * 1e-12  # 1 um^2 = 1e-12 m^2


def irradiance_mW_per_cm2(p_uW) -> np.ndarray:
    """LED power (uW) -> beam irradiance (mW/cm^2) over the full beam spot.

    Phi[W/m^2] = P[W] / A[m^2]; 1 W/m^2 = 0.1 mW/cm^2.
    """
    return 0.1 * (np.asarray(p_uW, dtype=float) * 1e-6) / _BEAM_AREA_M2


# X-axis ticks for the two modes: raw LED power (uW) and the same four points
# expressed as irradiance (mW/cm^2).
_POWER_TICKS = [6, 12, 18, 24]
_IRRADIANCE_TICKS = irradiance_mW_per_cm2(_POWER_TICKS)


def _x_axis(x_mode: str):
    """Return (converter, ticks, xlabel) for an x axis in ``x_mode``.

    "led_power" keeps the historical raw-power axis; "irradiance" divides by the
    beam spot area. Only the x axis changes -- legends and the shaded LED-on
    annotations stay in uW in both modes.
    """
    if x_mode == "led_power":
        return np.asarray, _POWER_TICKS, r"LED power ($\mu$W)"
    if x_mode == "irradiance":
        return irradiance_mW_per_cm2, _IRRADIANCE_TICKS, r"Irradiance (mW/cm$^2$)"
    raise ValueError(f"x_mode must be 'led_power' or 'irradiance', got {x_mode!r}")

# All outputs of this script land in this dedicated folder under figs/, with no
# chip/procedure/subcategory hierarchy (these comparisons span two chips).
OUTPUT_SUBDIR = Path("figs/it_sequential_and_powerlaw_67_75may14_365nm")

# Sequential It panels (holes / negative Vg), drawn top -> bottom.
SEQUENTIAL: list[dict] = [
    {
        "chip": 67,
        "label": r"hBN, $V_g=-0.4$ V",
        "color": "#377eb8",
        "date": "2025-10-14",
        "seqs": [41, 42, 43, 44],
    },
    {
        "chip": 75,
        "label": r"Biotite, $V_g=-0.5$ V",
        "color": "#e41a1c",
        "date": "2026-05-14",
        "seqs": [89, 90, 91, 92],
    },
]

# Power-law panel: negative Vg (holes) only, for both chips.
CHIPS: list[dict] = [
    {
        "chip": 67,
        "label": "67 hBN",
        "color": "#377eb8",
        "date": "2025-10-14",
        "vg_groups": [
            {"vg_v": -0.4, "seqs": [41, 42, 43, 44]},
        ],
    },
    {
        "chip": 75,
        "label": "75 Bio",
        "color": "#e41a1c",
        "date": "2026-05-14",
        # 2026-05-14 has holes only; no positive-Vg sweep exists that day.
        "vg_groups": [
            {"vg_v": -0.5, "seqs": [89, 90, 91, 92]},
        ],
    },
]

_EXTRACTOR = CorrectedDeltaIExtractor(
    fit_t_start=FIT_T_START,
    fit_t_end=FIT_T_END,
    eval_t_pre=EVAL_T_PRE,
    eval_t_post=EVAL_T_POST,
)


def delta_i_for_row(row: dict) -> float | None:
    parquet_path = Path(row.get("parquet_path") or "")
    if not parquet_path.exists():
        return None
    meas = read_measurement_parquet(parquet_path)
    meta = {
        "run_id": row["run_id"],
        "chip_number": int(row["chip_number"]),
        "chip_group": str(row.get("chip_group", "Alisson")),
        "procedure": row.get("proc", "It"),
        "extraction_version": "fallback",
    }
    metric = _EXTRACTOR.extract(meas, meta)
    if metric is None or metric.value_float is None:
        return None
    v = metric.value_float
    return v if np.isfinite(v) else None


def curve_for_group(
    hist: pl.DataFrame, date: str, group: dict
) -> tuple[np.ndarray, np.ndarray]:
    rows = hist.filter(
        pl.col("seq").is_in(group["seqs"]),
        pl.col("date") == date,
        pl.col("proc") == "It",
        pl.col("has_light"),
        pl.col("wavelength_nm") == WAVELENGTH_NM,
    ).sort("irradiated_power_w")
    powers_uW: list[float] = []
    di_uA: list[float] = []
    for row in rows.iter_rows(named=True):
        v = delta_i_for_row(row)
        p = row.get("irradiated_power_w")
        if v is None or p is None or not np.isfinite(p):
            continue
        powers_uW.append(float(p) * 1e6)
        di_uA.append(float(v) * 1e6)
    return np.asarray(powers_uW), np.asarray(di_uA)


def power_law_fit(
    p: np.ndarray, di: np.ndarray
) -> tuple[float, np.ndarray, np.ndarray]:
    mask = (p > 0) & (di > 0) & np.isfinite(p) & np.isfinite(di)
    if mask.sum() < 2:
        return float("nan"), np.array([]), np.array([])
    gamma, log_a = np.polyfit(np.log10(p[mask]), np.log10(di[mask]), 1)
    a = 10.0**log_a
    p_fit = np.geomspace(p[mask].min(), p[mask].max(), 100)
    return float(gamma), p_fit, a * p_fit**gamma


def plot_sequential(
    ax: plt.Axes,
    hist: pl.DataFrame,
    group: dict,
    config: PlotConfig,
    annotate_led: bool = True,
) -> float:
    """Stitch the raw It segments end-to-end. When ``annotate_led`` is set,
    shade each LED-on window and label its power. Returns total stitched time."""
    rows = hist.filter(
        pl.col("seq").is_in(group["seqs"]),
        pl.col("date") == group["date"],
        pl.col("proc") == "It",
        pl.col("has_light"),
        pl.col("wavelength_nm") == WAVELENGTH_NM,
    ).sort("irradiated_power_w")
    if rows.height == 0:
        print(f"[warn] no It traces for {group['label']}")
        return 0.0

    line_color = group["color"]
    all_y: list[float] = []
    time_offset = 0.0
    label_used = False
    led_spans: list[tuple[float, float, float]] = []  # (x_on0, x_on1, power_uW)

    for row in rows.iter_rows(named=True):
        meas = read_measurement_parquet(Path(row["parquet_path"]))
        t = meas["t (s)"].to_numpy().astype(np.float64)
        I = meas["I (A)"].to_numpy().astype(np.float64)
        vl = meas["VL (V)"].to_numpy().astype(np.float64)
        finite = np.isfinite(t) & np.isfinite(I)
        t, I, vl = t[finite], I[finite], vl[finite]
        if t.size == 0:
            continue

        # LED-on window for this segment (VL >= 0.1 V = illuminated).
        t0 = float(t[0])
        on = vl >= 0.1
        if on.any():
            x_on0 = float(t[on][0]) - t0 + time_offset
            x_on1 = float(t[on][-1]) - t0 + time_offset
            led_spans.append((x_on0, x_on1, float(row["irradiated_power_w"]) * 1e6))

        # Zero-base each segment; drop first sample (instrument glitch on restart).
        t_seg = t - t0
        y_seg = I * 1e6
        if t_seg.size > 1:
            t_seg = t_seg[1:]
            y_seg = y_seg[1:]

        ax.plot(
            t_seg + time_offset,
            y_seg,
            color=line_color,
            linewidth=TRACE_LINEWIDTH,
            label=group["label"] if not label_used else None,
        )
        label_used = True
        all_y.extend(y_seg.tolist())
        time_offset += float(t_seg[-1])

    ax.set_ylabel(r"$I_{ds}\ (\mu\mathrm{A})$")
    ax.legend(loc="best", framealpha=0.9, fontsize=LEGEND_FONTSIZE)

    y = np.array([v for v in all_y if np.isfinite(v)], dtype=float)
    if y.size:
        y_min, y_max = float(y.min()), float(y.max())
        if y_max > y_min:
            pad = 0.05 * (y_max - y_min)
            ax.set_ylim(y_min - pad, y_max + pad)

    # Shade each LED-on window and label its power above the band.
    if annotate_led:
        blend = blended_transform_factory(ax.transData, ax.transAxes)
        for x0, x1, power in led_spans:
            ax.axvspan(x0, x1, color="0.7", alpha=config.light_window_alpha, lw=0)
            ax.text(
                0.5 * (x0 + x1),
                0.93,
                f"{power:.0f} µW",
                transform=blend,
                ha="center",
                va="top",
                fontsize=22,
                fontweight="bold",
            )
    return time_offset


def add_linear_inset(
    ax: plt.Axes,
    curves: list[tuple[dict, dict, np.ndarray, np.ndarray]],
    *,
    x_mode: str = "led_power",
) -> plt.Axes:
    """Inset replica of the |Delta i_corr| vs power panel on a *linear* y axis,
    markers plus the same power-law fits. Placed in the empty mid-right band of
    the log panel (below the legend, between the two chips' point clouds)."""
    to_x, xticks, _ = _x_axis(x_mode)
    axin = ax.inset_axes([0.55, 0.24, 0.42, 0.42])
    axin.set_box_aspect(1.0)
    for chip, group, p, di in curves:
        di_abs = np.abs(di)
        gamma, p_fit, di_fit = power_law_fit(p, di_abs)
        axin.plot(
            to_x(p),
            di_abs,
            marker=MARKER,
            linestyle="none",
            color=chip["color"],
            markersize=INSET_MARKER_SIZE,
        )
        if p_fit.size:
            # Extrapolate the same fit down to P = 0 (a*P^gamma -> 0 for
            # gamma > 0) so the curve meets the inset's x = 0 edge.
            a = float(di_fit[0]) / float(p_fit[0]) ** gamma
            p_ext = np.linspace(0.0, float(p_fit[-1]), 400)
            axin.plot(
                to_x(p_ext),
                a * p_ext**gamma,
                linestyle=FIT_LINESTYLE,
                color=chip["color"],
                lw=INSET_FIT_LINEWIDTH,
            )
    axin.set_xticks(xticks)
    axin.set_yticks([0, 20, 40])
    axin.set_xlim(left=0.0)
    axin.set_ylim(-5.0, 45.0)
    for spine in axin.spines.values():
        spine.set_linewidth(1.5)
    axin.patch.set_alpha(0.9)
    return axin


def plot_power_law(
    ax: plt.Axes,
    curves: list[tuple[dict, dict, np.ndarray, np.ndarray]],
    *,
    x_mode: str = "led_power",
    y_ticks: list[float] | None = None,
    linear_inset: bool = False,
    legend_fontsize: float | None = LEGEND_FONTSIZE,
) -> None:
    to_x, xticks, xlabel = _x_axis(x_mode)
    for chip, group, p, di in curves:
        di_abs = np.abs(di)
        gamma, p_fit, di_fit = power_law_fit(p, di_abs)
        label = f"{chip['label']}, $V_g$={group['vg_v']:+g} V, $\\gamma={gamma:.2f}$"
        ax.plot(
            to_x(p),
            di_abs,
            marker=MARKER,
            linestyle="none",
            color=chip["color"],
            markersize=MARKER_SIZE,
            label=label,
        )
        if p_fit.size:
            ax.plot(
                to_x(p_fit),
                di_fit,
                linestyle=FIT_LINESTYLE,
                color=chip["color"],
                linewidth=FIT_LINEWIDTH,
            )
        print(
            f"Alisson{chip['chip']} Vg={group['vg_v']:+g} V  n={p.size}  "
            f"P=[{p.min():.2f},{p.max():.2f}] µW  "
            f"|Δi_corr|=[{di_abs.min():.3g},{di_abs.max():.3g}] µA  γ={gamma:.3f}"
        )

    ax.set_yscale("log")
    ax.set_xticks(xticks)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(r"$|\Delta i_{\mathrm{corr}}|$ ($\mu$A)")
    # Explicit decade-spaced labels instead of the default 10^n ticks. Minor
    # ticks are dropped so the log formatter cannot relabel them.
    if y_ticks is not None:
        ax.set_yticks(list(y_ticks))
        ax.set_yticklabels([f"{t:g}" for t in y_ticks])
        ax.yaxis.set_minor_locator(mticker.NullLocator())
    # Legend position in axes fraction (0,0 = bottom-left, 1,1 = top-right).
    # legend_fontsize=None falls back to the theme's rcParams size (30 pt).
    ax.legend(
        loc="upper left",
        bbox_to_anchor=(0.52, 0.8),
        bbox_transform=ax.transAxes,
        framealpha=0.9,
        fontsize=legend_fontsize,
    )
    if linear_inset:
        add_linear_inset(ax, curves, x_mode=x_mode)


def annotate_panel_letter(ax: plt.Axes, letter: str) -> None:
    """Stamp a bold panel letter outside the axes, above the y-axis label."""
    ax.text(
        -0.13,
        1.0,
        letter,
        transform=ax.transAxes,
        ha="left",
        va="bottom",
        fontweight="bold",
        fontsize=56,
    )


def build_figure(
    config: PlotConfig,
    histories: dict[int, pl.DataFrame],
    curves: list[tuple[dict, dict, np.ndarray, np.ndarray]],
    *,
    annotate_led: bool,
    filename: str,
    x_mode: str = "led_power",
    powerlaw_y_ticks: list[float] | None = None,
    powerlaw_linear_inset: bool = False,
    powerlaw_legend_fontsize: float | None = LEGEND_FONTSIZE,
) -> None:
    fig = plt.figure(figsize=(40, 20))
    gs = fig.add_gridspec(2, 2, width_ratios=[1, 1], height_ratios=[1, 1])
    ax_bio = fig.add_subplot(gs[0, 0])
    ax_hbn = fig.add_subplot(gs[1, 0], sharex=ax_bio)
    ax_pl = fig.add_subplot(gs[:, 1])

    totals: list[float] = []
    for ax, group in zip([ax_bio, ax_hbn], SEQUENTIAL):
        totals.append(
            plot_sequential(
                ax, histories[group["chip"]], group, config, annotate_led=annotate_led
            )
        )

    ax_bio.tick_params(axis="x", labelbottom=False)
    ax_hbn.set_xlabel(r"t (s)")
    ax_bio.set_xlim(0.0, max([t for t in totals if t > 0], default=1.0))

    plot_power_law(
        ax_pl,
        curves,
        x_mode=x_mode,
        y_ticks=powerlaw_y_ticks,
        linear_inset=powerlaw_linear_inset,
        legend_fontsize=powerlaw_legend_fontsize,
    )

    annotate_panel_letter(ax_bio, "a")
    annotate_panel_letter(ax_hbn, "b")
    annotate_panel_letter(ax_pl, "c")

    plt.tight_layout()
    out = config.get_output_path(filename, create_dirs=True)
    plt.savefig(out, dpi=config.dpi, bbox_inches="tight")
    plt.close(fig)
    print(f"saved {out}")


def build_powerlaw_only_figure(
    config: PlotConfig,
    curves: list[tuple[dict, dict, np.ndarray, np.ndarray]],
    *,
    filename: str,
    x_mode: str = "led_power",
) -> None:
    """Standalone semilog-y |Δi_corr| vs power figure (panel c only)."""
    fig, ax = plt.subplots(figsize=(20, 20))
    plot_power_law(ax, curves, x_mode=x_mode)
    plt.tight_layout()
    out = config.get_output_path(filename, create_dirs=True)
    plt.savefig(out, dpi=config.dpi, bbox_inches="tight")
    plt.close(fig)
    print(f"saved {out}")


def plot_responsivity(
    ax: plt.Axes,
    curves: list[tuple[dict, dict, np.ndarray, np.ndarray]],
    *,
    x_mode: str = "led_power",
) -> None:
    """Responsivity R = |Delta i_corr| / P vs LED power, semilog-y, with
    independent power-law fits. Since |Delta i| ~ P^gamma, R ~ P^(gamma - 1);
    the fitted exponent is reported as gamma_R."""
    to_x, xticks, xlabel = _x_axis(x_mode)
    for chip, group, p, di in curves:
        # p is in uW and di in uA, so the ratio is already in A/W.
        resp = np.abs(di) / p
        # Fit lines are still drawn; the exponent is reported to stdout only,
        # not in the legend.
        gamma_r, p_fit, r_fit = power_law_fit(p, resp)
        label = f"{chip['label']}, $V_g$={group['vg_v']:+g} V"
        ax.plot(
            to_x(p),
            resp,
            marker=MARKER,
            linestyle="none",
            color=chip["color"],
            markersize=MARKER_SIZE,
            label=label,
        )
        if p_fit.size:
            ax.plot(
                to_x(p_fit),
                r_fit,
                linestyle=FIT_LINESTYLE,
                color=chip["color"],
                linewidth=FIT_LINEWIDTH,
            )
        print(
            f"Alisson{chip['chip']} Vg={group['vg_v']:+g} V  n={p.size}  "
            f"P=[{p.min():.2f},{p.max():.2f}] \u00b5W  "
            f"R=[{resp.min():.3g},{resp.max():.3g}] A/W  \u03b3_R={gamma_r:.3f}"
        )

    ax.set_yscale("log")
    ax.set_xticks(xticks)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(r"$R$ (A/W)")
    # Legend inside the axes, same placement as the |delta i| vs power panel.
    ax.legend(
        loc="upper left",
        bbox_to_anchor=(0.52, 0.8),
        bbox_transform=ax.transAxes,
        framealpha=0.9,
        fontsize=LEGEND_FONTSIZE,
    )


def build_responsivity_only_figure(
    config: PlotConfig,
    curves: list[tuple[dict, dict, np.ndarray, np.ndarray]],
    *,
    filename: str,
    x_mode: str = "led_power",
) -> None:
    """Standalone semilog-y responsivity vs power figure."""
    fig, ax = plt.subplots(figsize=(20, 20))
    plot_responsivity(ax, curves, x_mode=x_mode)
    plt.tight_layout()
    out = config.get_output_path(filename, create_dirs=True)
    plt.savefig(out, dpi=config.dpi, bbox_inches="tight")
    plt.close(fig)
    print(f"saved {out}")


def plot_corrected_overlay(
    ax: plt.Axes, hist: pl.DataFrame, group: dict, config: PlotConfig
) -> list[tuple[float, tuple]]:
    """Drift-corrected I(t) overlay for one chip: stretched-exp fit on
    [FIT_T_START, FIT_T_END] subtracted, re-zeroed at EVAL_T_PRE, traces colored
    by power (plasma). Returns [(power_uW, rgba), ...] for a shared legend."""
    rows = hist.filter(
        pl.col("seq").is_in(group["seqs"]),
        pl.col("date") == group["date"],
        pl.col("proc") == "It",
        pl.col("has_light"),
        pl.col("wavelength_nm") == WAVELENGTH_NM,
    ).sort("irradiated_power_w")
    if rows.height == 0:
        print(f"[warn] no It traces for {group['label']}")
        return []

    seg_t: list[np.ndarray] = []
    seg_I_corr: list[np.ndarray] = []
    seg_power: list[float] = []
    for row in rows.iter_rows(named=True):
        meas = read_measurement_parquet(Path(row["parquet_path"]))
        t = meas["t (s)"].to_numpy().astype(np.float64)
        I = meas["I (A)"].to_numpy().astype(np.float64)
        finite = np.isfinite(t) & np.isfinite(I)
        t, I = t[finite], I[finite]
        if t.size == 0:
            continue

        mask = (t >= FIT_T_START) & (t <= FIT_T_END)
        if mask.sum() >= 10:
            fit = fit_stretched_exponential(t[mask], I[mask])
            drift = stretched_exponential(
                t, fit["baseline"], fit["amplitude"], fit["tau"], fit["beta"]
            )
            I_corr = I - drift
            idx_pre = int(np.argmin(np.abs(t - EVAL_T_PRE)))
            I_corr = I_corr - I_corr[idx_pre]
        else:
            idx_pre = int(np.argmin(np.abs(t - EVAL_T_PRE)))
            I_corr = I - I[idx_pre]

        seg_t.append(t)
        seg_I_corr.append(I_corr * 1e6)
        seg_power.append(float(row["irradiated_power_w"]) * 1e6)

    n = len(seg_t)
    cmap = mpl.colormaps["plasma"]
    cmap_levels = np.linspace(0.15, 0.85, max(1, n))

    legend_info: list[tuple[float, tuple]] = []
    t_totals: list[float] = []
    for i, (t_full, ic_uA) in enumerate(zip(seg_t, seg_I_corr)):
        color = cmap(cmap_levels[i])
        ax.plot(t_full, ic_uA, color=color, linewidth=4.0)
        t_totals.append(float(t_full[-1]))
        legend_info.append((seg_power[i], color))

    ax.axvspan(
        EVAL_T_PRE, EVAL_T_POST, color="0.7", alpha=config.light_window_alpha, lw=0
    )

    x_lo = 50.0
    x_hi = None
    if t_totals:
        T_total = float(np.median(t_totals))
        if np.isfinite(T_total) and T_total > 0:
            x_hi = T_total
            ax.set_xlim(x_lo, x_hi)
    ax.set_xticks([60, 120, 180])

    visible_y: list[float] = []
    for t_full, ic_uA in zip(seg_t, seg_I_corr):
        m = t_full >= x_lo
        if x_hi is not None:
            m &= t_full <= x_hi
        visible_y.extend(ic_uA[m].tolist())
    y = np.array([v for v in visible_y if np.isfinite(v)], dtype=float)
    if y.size:
        y_min, y_max = float(y.min()), float(y.max())
        if y_max > y_min:
            pad = config.padding_fraction * (y_max - y_min)
            ax.set_ylim(y_min - pad, y_max + pad)

    ax.set_xlabel(r"$t\ (\mathrm{s})$")
    ax.set_ylabel(r"$I_{\mathrm{corr}}\ (\mu\mathrm{A})$")
    return legend_info


def build_overlay_figure(
    config: PlotConfig,
    histories: dict[int, pl.DataFrame],
    *,
    filename: str,
    power_mode: str = "led_power",
) -> None:
    """1x2 drift-corrected I(t) overlay. ``power_mode`` only sets how the shared
    legend labels each trace: raw LED power (uW) or irradiance (mW/cm^2)."""
    if power_mode not in ("led_power", "irradiance"):
        raise ValueError(
            f"power_mode must be 'led_power' or 'irradiance', got {power_mode!r}"
        )
    fig, (ax_a, ax_b) = plt.subplots(1, 2, figsize=(40, 20))

    legend_info: list[tuple[float, tuple]] = []
    for ax, group in zip([ax_a, ax_b], SEQUENTIAL):
        info = plot_corrected_overlay(ax, histories[group["chip"]], group, config)
        if info and not legend_info:
            legend_info = info

    annotate_panel_letter(ax_a, "a")
    annotate_panel_letter(ax_b, "b")

    if legend_info:
        if power_mode == "irradiance":
            labels = [
                f"{float(irradiance_mW_per_cm2(power)):.0f} mW/cm²"
                for power, _ in legend_info
            ]
            legend_title = "Irradiance"
        else:
            labels = [f"{power:.0f} µW" for power, _ in legend_info]
            legend_title = "LED power"
        handles = [
            Line2D([0], [0], color=color, lw=13.0, label=label)
            for (_, color), label in zip(legend_info, labels)
        ]
        fig.legend(
            handles=handles,
            title=legend_title,
            loc="lower center",
            bbox_to_anchor=(0.5, -0.04),
            ncol=len(handles),
            framealpha=0.9,
            fontsize=42,
            title_fontsize=46,
        )
    plt.tight_layout()

    out = config.get_output_path(filename, create_dirs=True)
    plt.savefig(out, dpi=config.dpi, bbox_inches="tight")
    plt.close(fig)
    print(f"saved {out}")


def main() -> None:
    # Route all outputs to a dedicated flat folder under figs/, bypassing the
    # default chip/procedure/subcategory hierarchy.
    config = PlotConfig(
        output_dir=OUTPUT_SUBDIR,
        chip_subdir_enabled=False,
        use_proc_subdirs=False,
        auto_subcategories=False,
    )
    set_plot_style(config.theme)

    histories = {
        chip: pl.read_parquet(
            Path(
                f"data/03_derived/chip_histories_enriched/Alisson{chip}_history.parquet"
            )
        )
        for chip in {g["chip"] for g in SEQUENTIAL} | {c["chip"] for c in CHIPS}
    }

    curves: list[tuple[dict, dict, np.ndarray, np.ndarray]] = []
    for chip in CHIPS:
        hist = histories[chip["chip"]]
        for group in chip["vg_groups"]:
            p, di = curve_for_group(hist, chip["date"], group)
            if p.size == 0:
                print(f"[warn] no data for Alisson{chip['chip']} Vg={group['vg_v']}")
                continue
            curves.append((chip, group, p, di))

    # Original (no LED/power annotation) — kept alongside the annotated version.
    build_figure(
        config,
        histories,
        curves,
        annotate_led=False,
        filename="Alisson67_75may14_It_sequential_holes_and_powerlaw_365nm",
    )
    # Annotated version: shaded LED-on windows + per-segment power labels.
    build_figure(
        config,
        histories,
        curves,
        annotate_led=True,
        filename="Alisson67_75may14_It_sequential_holes_and_powerlaw_365nm_led",
    )
    # Standalone semilog-y power-law panel only (matches panel c of the composite).
    build_powerlaw_only_figure(
        config,
        curves,
        filename="Alisson67_75may14_powerlaw_365nm",
    )
    # Standalone responsivity (R = |di_corr|/P) vs LED power.
    build_responsivity_only_figure(
        config,
        curves,
        filename="Alisson67_75may14_responsivity_365nm",
    )
    # Irradiance versions of every figure whose x axis is power: the x axis
    # becomes Phi = P_LED / A_beam (W/m^2). Legends and the shaded LED-on
    # annotations stay in uW.
    build_figure(
        config,
        histories,
        curves,
        annotate_led=False,
        filename=(
            "Alisson67_75may14_It_sequential_holes_and_powerlaw_365nm_irradiance"
        ),
        x_mode="irradiance",
    )
    # Same panel c as the ..._irradiance_inset composite (linear-scale inset,
    # labelled 0.2/2/20 ticks, same legend), with the LED-on annotations on.
    build_figure(
        config,
        histories,
        curves,
        annotate_led=True,
        filename=(
            "Alisson67_75may14_It_sequential_holes_and_powerlaw_365nm_led_irradiance"
        ),
        x_mode="irradiance",
        powerlaw_y_ticks=[0.2, 2, 20],
        powerlaw_linear_inset=True,
    )
    # Same composite as ..._365nm_irradiance, but panel c carries a linear-scale
    # inset (same points + fits) and labelled 0.2/2/20 ticks in place of 10^n.
    build_figure(
        config,
        histories,
        curves,
        annotate_led=False,
        filename=(
            "Alisson67_75may14_It_sequential_holes_and_powerlaw_365nm"
            "_irradiance_inset"
        ),
        x_mode="irradiance",
        powerlaw_y_ticks=[0.2, 2, 20],
        powerlaw_linear_inset=True,
    )
    build_powerlaw_only_figure(
        config,
        curves,
        filename="Alisson67_75may14_powerlaw_365nm_irradiance",
        x_mode="irradiance",
    )
    build_responsivity_only_figure(
        config,
        curves,
        filename="Alisson67_75may14_responsivity_365nm_irradiance",
        x_mode="irradiance",
    )
    # Standalone 1x2 drift-corrected I(t) overlay (a = Biotite, b = hBN), with
    # the shared legend in LED power and in irradiance.
    build_overlay_figure(
        config,
        histories,
        filename="Alisson67_75may14_corrected_overlay_holes_365nm_1x2",
    )
    build_overlay_figure(
        config.model_copy(update={"light_window_alpha": 0.25}),
        histories,
        filename="Alisson67_75may14_corrected_overlay_holes_365nm_1x2_irradiance",
        power_mode="irradiance",
    )


if __name__ == "__main__":
    main()
