"""
Per-chip 365 nm IVg triplet plots + cross-chip photocurrent comparison.

Outputs (4 figures total):

1-3. One figure per chip showing the OFF -> ON -> OFF triplet at 365 nm
     (raw I_ds vs Vg).
4.   Overlay of photocurrent (I_on - I_off) vs Vg at 365 nm for all 3 chips,
     one trace per chip, labelled by material from
     config/encap_characteristics.yaml.

Run from the repo root:
    python scripts/plot_ivg_365nm_triplet_compare.py
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import polars as pl
import yaml
from scipy.signal import savgol_filter

sys.path.insert(0, str(Path(__file__).resolve().parent))

from plot_ivg_photocurrent_triplets import (  # noqa: E402
    DATASETS as _WL_DATASETS,
)

from src.core.utils import read_measurement_parquet  # noqa: E402
from src.plotting.shared.config import PlotConfig  # noqa: E402
from src.plotting.shared.styles import set_plot_style  # noqa: E402
from src.plotting.shared.plot_utils import (  # noqa: E402
    _savgol_derivative_corrected,
)
from src.plotting.transconductance import auto_select_savgol_params  # noqa: E402

ENCAP_PATH = Path("config/encap_characteristics.yaml")
WAVELENGTH_NM = 365
# Laser spot area (µm²). `irradiated_power_w` is the total beam power over this
# spot; the power on a device is scaled by A_device / A_beam.
BEAM_AREA_UM2 = 1.2e5
INSET_VG_CENTER = -2.6  # V — center of inset zoom window
INSET_VG_HALFWIDTH = 0.1  # V — half-width of Vg window in inset

# Per-chip (date, list of (off_before, on, off_after) triplets) covering the
# four-wavelength sweep — sourced from plot_ivg_photocurrent_triplets.py so
# the seq lists don't drift between the two scripts.
WAVELENGTH_TRIPLETS_BY_CHIP: dict[int, tuple[str, list[tuple[int, int, int]]]] = {
    d.chip_number: (d.date, d.triplets) for d in _WL_DATASETS
}


@dataclass(frozen=True)
class Triplet:
    chip_number: int
    date: str
    off_before: int
    on: int
    off_after: int
    # Left inset (around CNP / negative-Vg side)
    inset_vg: float = INSET_VG_CENTER
    inset_halfwidth: float = INSET_VG_HALFWIDTH
    # (x0, y0, w, h) in axes-fraction
    inset_bbox: tuple[float, float, float, float] = (0.55, 0.08, 0.2, 0.2)  # (x,y,w,h)
    # Right inset (positive-Vg side, default ~2.5 V, bottom-right)
    inset2_vg: float = 2.5
    inset2_halfwidth: float = INSET_VG_HALFWIDTH
    inset2_bbox: tuple[float, float, float, float] = (0.78, 0.08, 0.2, 0.2)


# 365 nm triplets per chip (off_before, on, off_after)
TRIPLETS: list[Triplet] = [
    Triplet(
        74,
        "2026-04-21",
        56,
        57,
        58,
        inset_vg=-3.6,
        # (x0, y0, w, h) in axes-fraction
        inset_bbox=(0.08, 0.25, 0.2, 0.2),  # upper-middle
        inset2_vg=2.5,
        inset2_bbox=(0.75, 0.28, 0.2, 0.2),  # bottom-right
    ),
    Triplet(
        72,
        "2026-04-28",
        88,
        89,
        90,
        inset_vg=-1.5,
        # (x0, y0, w, h) in axes-fraction
        inset_bbox=(0.12, 0.25, 0.2, 0.2),  # bottom-left
        inset2_vg=2.25,
        inset2_bbox=(0.7, 0.25, 0.2, 0.2),  # bottom-right
    ),
    Triplet(
        80,
        "2026-05-04",
        122,
        123,
        124,
        # (x0, y0, w, h) in axes-fraction
        inset_bbox=(0.12, 0.25, 0.2, 0.2),  # upper-right
        inset2_vg=2.25,
        inset2_bbox=(0.7, 0.25, 0.2, 0.2),  # bottom-right
    ),
    Triplet(
        75,
        "2026-09-03",
        237,
        238,
        239,
        inset_vg=-2.0,
        inset_bbox=(0.12, 0.25, 0.2, 0.2),
        inset2_vg=2.5,
        inset2_bbox=(0.7, 0.25, 0.2, 0.2),
    ),
]


def _history_path(chip_number: int) -> Path:
    return Path(f"data/02_stage/chip_histories/Alisson{chip_number}_history.parquet")


def _load_seq(hist: pl.DataFrame, seq: int) -> pl.DataFrame:
    row = hist.filter(pl.col("seq") == seq).row(0, named=True)
    return read_measurement_parquet(row["parquet_path"])


def _triplet_available(triplet: Triplet) -> bool:
    """True if all three of the triplet's IVg seqs exist in the chip history.

    Guards against stale seq numbers after a history rebuild — a missing
    seq means this triplet is skipped (with a warning) rather than crashing.
    """
    path = _history_path(triplet.chip_number)
    if not path.exists():
        print(f"[warn] no history for Alisson{triplet.chip_number}; skipping")
        return False
    hist = pl.read_parquet(path).filter(pl.col("proc") == "IVg")
    present = set(hist["seq"].to_list())
    needed = {triplet.off_before, triplet.on, triplet.off_after}
    missing = sorted(needed - present)
    if missing:
        print(
            f"[warn] Alisson{triplet.chip_number}: IVg seqs {missing} not in "
            f"history; skipping this triplet"
        )
        return False
    return True


def _load_materials() -> dict[int, str]:
    raw = yaml.safe_load(ENCAP_PATH.read_text())
    materials: dict[int, str] = {}
    for k, v in raw.items():
        # Skip shared blocks (`geometry:`, `materials:`) — only per-chip
        # entries are keyed by an integer chip number.
        try:
            chip = int(k)
        except (TypeError, ValueError):
            continue
        if isinstance(v, dict):
            materials[chip] = v.get("material", "?")
    return materials


def _device_areas_um2() -> dict[int, float]:
    """Per-chip flake area (µm²) from config/encap_characteristics.yaml."""
    raw = yaml.safe_load(ENCAP_PATH.read_text())
    areas: dict[int, float] = {}
    for k, v in raw.items():
        try:
            chip = int(k)
        except (TypeError, ValueError):
            continue
        if isinstance(v, dict) and "flake_area_um2" in v:
            areas[chip] = float(v["flake_area_um2"])
    return areas


def _enriched_history_path(chip_number: int) -> Path:
    return Path(
        f"data/03_derived/chip_histories_enriched/Alisson{chip_number}_history.parquet"
    )


def _first_half_sweep(vg: np.ndarray) -> slice:
    """0 -> Vgmin -> 0 -> Vgmax -> 0 (first half of full IVg sweep)."""
    i_max = int(np.argmax(vg))
    tail = vg[i_max:]
    below = np.where(tail <= 0.0)[0]
    end = i_max + int(below[0]) if below.size else len(vg) - 1
    return slice(0, end + 1)


def _forward_sweep_slice(vg: np.ndarray) -> slice:
    """Monotonic ascending leg V_min -> V_max of the full IVg sweep.

    Picks the first argmin, then the next argmax that follows it. For the
    standard 0 -> Vmin -> 0 -> Vmax -> 0 -> Vmin -> 0 pattern this is the
    monotonic up-leg from Vmin through 0 to Vmax.
    """
    i_min = int(np.argmin(vg))
    after = vg[i_min:]
    i_max_rel = int(np.argmax(after))
    return slice(i_min, i_min + i_max_rel + 1)


def _backward_sweep_slice(vg: np.ndarray) -> slice:
    """Monotonic descending leg V_max -> V_min that follows the forward leg.

    Continues from the argmax found by `_forward_sweep_slice` to the next
    argmin after it — i.e. the return leg from Vmax back down through 0 to
    Vmin in the standard 0 -> Vmin -> 0 -> Vmax -> 0 -> Vmin -> 0 pattern.
    """
    i_min = int(np.argmin(vg))
    i_max = i_min + int(np.argmax(vg[i_min:]))
    after = vg[i_max:]
    i_min_rel = int(np.argmin(after))
    return slice(i_max, i_max + i_min_rel + 1)


def _label(chip_number: int, materials: dict[int, str]) -> str:
    mat = materials.get(chip_number, "?")
    return f"{chip_number} ({mat})"


def _y_range_in_window(
    curves: list[tuple[np.ndarray, np.ndarray]],
    vg_center: float,
    vg_half: float,
) -> tuple[float, float]:
    """Min/max of all y values whose Vg is within [center-half, center+half]."""
    vals: list[float] = []
    for vg, y in curves:
        m = (vg >= vg_center - vg_half) & (vg <= vg_center + vg_half)
        if m.any():
            vals.extend(y[m].tolist())
    if not vals:
        return 0.0, 1.0
    return float(np.min(vals)), float(np.max(vals))


def _add_zoom_inset(
    ax,
    curves: list[tuple[np.ndarray, np.ndarray, str, dict]],
    vg_center: float,
    vg_half: float,
    bbox: tuple[float, float, float, float],
    *,
    y_fmt: str = "%.0f",
) -> None:
    """Draw a zoom inset on `ax` showing `curves` within
    [vg_center - vg_half, vg_center + vg_half], placed at axes-fraction `bbox`."""
    from matplotlib.ticker import FixedLocator, FormatStrFormatter

    xy_curves = [(vg, y) for vg, y, _, _ in curves]
    y_lo, y_hi = _y_range_in_window(xy_curves, vg_center, vg_half)
    y_pad = 0.08 * (y_hi - y_lo) if y_hi > y_lo else 0.05 * abs(y_hi or 1.0)
    x_lo = vg_center - vg_half
    x_hi = vg_center + vg_half

    axins = ax.inset_axes(list(bbox))
    for vg, y, _, kw in curves:
        axins.plot(vg, y, **kw)
    axins.axvline(vg_center, color="k", linewidth=0.6, alpha=0.4, linestyle="-")
    axins.set_xlim(x_lo, x_hi)
    axins.set_ylim(y_lo - y_pad, y_hi + y_pad)

    frac = 0.20
    xa, xb = axins.get_xlim()
    ya, yb = axins.get_ylim()
    axins.xaxis.set_major_locator(
        FixedLocator([xa + frac * (xb - xa), xb - frac * (xb - xa)])
    )
    axins.yaxis.set_major_locator(
        FixedLocator([ya + frac * (yb - ya), yb - frac * (yb - ya)])
    )
    axins.xaxis.set_major_formatter(FormatStrFormatter("%.1f"))
    axins.yaxis.set_major_formatter(FormatStrFormatter(y_fmt))
    axins.tick_params(axis="both", labelsize=39, length=4, pad=3)
    for spine in axins.spines.values():
        spine.set_linewidth(0.8)

    ax.indicate_inset_zoom(axins, edgecolor="0.4", alpha=0.6, linewidth=0.8)


def _draw_triplet_on_ax(
    ax,
    triplet: Triplet,
    materials: dict[int, str],
    *,
    show_legend: bool = True,
    show_title: bool = False,
    include_off_after: bool = True,
    legend_fontsize_delta: float = 0.0,
) -> None:
    """Draw OFF -> ON -> OFF triplet (with inset) onto a given axes.

    When ``include_off_after`` is False, only the ``(1) OFF (before)`` and
    ``(2) ON`` traces are drawn (and the insets show only those two).
    ``legend_fontsize_delta`` bumps the legend font size relative to the
    theme default (in points)."""
    hist = pl.read_parquet(_history_path(triplet.chip_number))
    hist = hist.filter(pl.col("proc") == "IVg")

    off1 = _load_seq(hist, triplet.off_before)
    on = _load_seq(hist, triplet.on)

    off_label = "(1) OFF (before)" if include_off_after else "(1) LED OFF"
    on_label = "(2) ON" if include_off_after else "(2) LED ON"
    curves: list[tuple[np.ndarray, np.ndarray, str, dict]] = [
        (
            off1["Vg (V)"].to_numpy(),
            off1["I (A)"].to_numpy() * 1e6,
            off_label,
            {"linewidth": 3.7, "linestyle": "--"},
        ),
        (
            on["Vg (V)"].to_numpy(),
            on["I (A)"].to_numpy() * 1e6,
            on_label,
            {"linewidth": 3.3},
        ),
    ]
    if include_off_after:
        off2 = _load_seq(hist, triplet.off_after)
        curves.append(
            (
                off2["Vg (V)"].to_numpy(),
                off2["I (A)"].to_numpy() * 1e6,
                "(3) OFF (after)",
                {"linewidth": 3.7, "linestyle": ":"},
            )
        )

    for vg, y, label, kw in curves:
        ax.plot(vg, y, label=label, **kw)

    ax.set_xlabel("$\\rm{V_g\\ (V)}$")
    ax.set_ylabel("$\\rm{I_{ds}\\ (\\mu A)}$")
    if show_title:
        ax.set_title(_label(triplet.chip_number, materials))
    ax.set_ylim(bottom=0)
    if show_legend:
        legend_kw: dict = {"loc": "best"}
        if legend_fontsize_delta:
            legend_kw["fontsize"] = (
                plt.rcParams["legend.fontsize"] + legend_fontsize_delta
            )
        ax.legend(**legend_kw)

    _add_zoom_inset(
        ax,
        curves,
        triplet.inset_vg,
        triplet.inset_halfwidth,
        triplet.inset_bbox,
        y_fmt="%.0f",
    )
    _add_zoom_inset(
        ax,
        curves,
        triplet.inset2_vg,
        triplet.inset2_halfwidth,
        triplet.inset2_bbox,
        y_fmt="%.0f",
    )


def _draw_photocurrent_subtractions_on_ax(
    ax,
    triplet: Triplet,
    materials: dict[int, str],
    *,
    show_legend: bool = True,
    show_title: bool = False,
    show_inset: bool = False,
) -> None:
    """Draw all 3 photocurrent subtractions (2)-(1), (2)-(3), (3)-(1) onto a
    given axes, with smoothed forward sweep + a zoom inset."""
    hist = pl.read_parquet(_history_path(triplet.chip_number))
    hist = hist.filter(pl.col("proc") == "IVg")

    off1 = _load_seq(hist, triplet.off_before)
    on = _load_seq(hist, triplet.on)
    off2 = _load_seq(hist, triplet.off_after)

    vg1 = off1["Vg (V)"].to_numpy()
    i1 = off1["I (A)"].to_numpy()
    vg2 = on["Vg (V)"].to_numpy()
    i2 = on["I (A)"].to_numpy()
    vg3 = off2["Vg (V)"].to_numpy()
    i3 = off2["I (A)"].to_numpy()

    n = min(len(vg1), len(vg2), len(vg3))
    if not (
        np.allclose(vg1[:n], vg2[:n], atol=1e-6)
        and np.allclose(vg2[:n], vg3[:n], atol=1e-6)
    ):
        print(
            f"[warn] Vg arrays not aligned for Alisson{triplet.chip_number}; "
            f"subtracting by sample index anyway"
        )
    vg = vg2[:n]

    subs: list[tuple[np.ndarray, str, dict]] = [
        ((i2[:n] - i1[:n]) * 1e6, "(2)-(1)", {"linewidth": 3.7, "linestyle": "-"}),
        ((i3[:n] - i2[:n]) * 1e6, "(3)-(2)", {"linewidth": 3.3, "linestyle": "--"}),
        ((i3[:n] - i1[:n]) * 1e6, "(3)-(1)", {"linewidth": 3.7, "linestyle": ":"}),
    ]

    # Plot raw faded + smoothed bold, both restricted to the first-half sweep.
    s = _first_half_sweep(vg)
    vg_half = vg[s]
    smoothed_curves: list[tuple[np.ndarray, np.ndarray, str, dict]] = []
    for i_ph, label, kw in subs:
        iph_half = i_ph[s]
        (line_full,) = ax.plot(
            vg_half,
            iph_half,
            linewidth=0.6,
            alpha=0.3,
            **{k: v for k, v in kw.items() if k == "linestyle"},
        )
        color = line_full.get_color()
        window, polyorder = auto_select_savgol_params(vg_half, iph_half, "auto")
        iph_smooth = np.asarray(
            savgol_filter(iph_half, window_length=window, polyorder=polyorder)
        )
        ax.plot(vg_half, iph_smooth, color=color, label=label, **kw)
        smoothed_curves.append((vg_half, iph_smooth, label, {**kw, "color": color}))

    ax.axhline(0.0, color="k", linewidth=0.5, alpha=0.5)
    ax.set_xlabel("$\\rm{V_g\\ (V)}$")
    ax.set_ylabel("$\\rm{I_{ph}\\ (\\mu A)}$")
    if show_title:
        ax.set_title(_label(triplet.chip_number, materials))
    if show_legend:
        ax.legend(loc="lower right")

    if not show_inset:
        return

    # Inset: zoom around triplet.inset_vg using the smoothed curves.
    vg_center = triplet.inset_vg
    xy_curves = [(v, y) for v, y, _, _ in smoothed_curves]
    y_lo, y_hi = _y_range_in_window(xy_curves, vg_center, INSET_VG_HALFWIDTH)
    y_pad = 0.08 * (y_hi - y_lo) if y_hi > y_lo else 0.05 * abs(y_hi or 1.0)
    x_lo = vg_center - INSET_VG_HALFWIDTH
    x_hi = vg_center + INSET_VG_HALFWIDTH

    axins = ax.inset_axes(list(triplet.inset_bbox))
    for v, y, _, kw in smoothed_curves:
        axins.plot(v, y, **kw)
    axins.axvline(vg_center, color="k", linewidth=0.6, alpha=0.4, linestyle="-")
    axins.set_xlim(x_lo, x_hi)
    axins.set_ylim(y_lo - y_pad, y_hi + y_pad)

    from matplotlib.ticker import FixedLocator, FormatStrFormatter

    frac = 0.20
    xa, xb = axins.get_xlim()
    ya, yb = axins.get_ylim()
    axins.xaxis.set_major_locator(
        FixedLocator([xa + frac * (xb - xa), xb - frac * (xb - xa)])
    )
    axins.yaxis.set_major_locator(
        FixedLocator([ya + frac * (yb - ya), yb - frac * (yb - ya)])
    )
    axins.xaxis.set_major_formatter(FormatStrFormatter("%.1f"))
    axins.yaxis.set_major_formatter(FormatStrFormatter("%.1f"))
    axins.tick_params(axis="both", labelsize=39, length=4, pad=3)
    for spine in axins.spines.values():
        spine.set_linewidth(0.8)

    ax.indicate_inset_zoom(axins, edgecolor="0.4", alpha=0.6, linewidth=0.8)


def plot_chip_photocurrent_subtractions(
    triplet: Triplet, materials: dict[int, str], config: PlotConfig
) -> None:
    fig, ax = plt.subplots(figsize=(20, 20))
    _draw_photocurrent_subtractions_on_ax(ax, triplet, materials)
    fig.tight_layout()

    filename = (
        f"Alisson{triplet.chip_number}_IVg_photocurrent_subs_"
        f"{WAVELENGTH_NM}nm_{triplet.date}"
    )
    out = config.get_output_path(
        filename,
        chip_number=triplet.chip_number,
        procedure="IVg",
        metadata={"has_light": True},
        special_type="photocurrent",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    plt.close(fig)
    print(f"saved {out}")


def plot_chip_triplet(
    triplet: Triplet, materials: dict[int, str], config: PlotConfig
) -> None:
    fig, ax = plt.subplots(figsize=(20, 20))
    _draw_triplet_on_ax(ax, triplet, materials)
    fig.tight_layout()

    filename = (
        f"Alisson{triplet.chip_number}_IVg_triplet_{WAVELENGTH_NM}nm_{triplet.date}"
    )
    out = config.get_output_path(
        filename,
        chip_number=triplet.chip_number,
        procedure="IVg",
        special_type="triplets",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    plt.close(fig)
    print(f"saved {out}")


def plot_photocurrent_overlay(
    triplets: list[Triplet], materials: dict[int, str], config: PlotConfig
) -> None:
    fig, ax = plt.subplots(figsize=(20, 20))

    for t in triplets:
        hist = pl.read_parquet(_history_path(t.chip_number))
        hist = hist.filter(pl.col("proc") == "IVg")

        off = _load_seq(hist, t.off_before)
        on = _load_seq(hist, t.on)

        vg_off = off["Vg (V)"].to_numpy()
        i_off = off["I (A)"].to_numpy()
        vg_on = on["Vg (V)"].to_numpy()
        i_on = on["I (A)"].to_numpy()

        n = min(len(vg_off), len(vg_on))
        if not np.allclose(vg_off[:n], vg_on[:n], atol=1e-6):
            print(
                f"[warn] Vg arrays not aligned for Alisson{t.chip_number}; "
                f"subtracting by sample index anyway"
            )

        vg = vg_on[:n]
        i_photo = (i_on[:n] - i_off[:n]) * 1e6  # µA

        s = _first_half_sweep(vg)
        vg_half = vg[s]
        iph_half = i_photo[s]

        (line_full,) = ax.plot(vg_half, iph_half, linewidth=0.6, alpha=0.3)
        color = line_full.get_color()

        window, polyorder = auto_select_savgol_params(vg_half, iph_half, "auto")
        iph_smooth = np.asarray(
            savgol_filter(iph_half, window_length=window, polyorder=polyorder)
        )
        ax.plot(
            vg_half,
            iph_smooth,
            color=color,
            label=_label(t.chip_number, materials),
            linewidth=3.7,
        )

    ax.axhline(0.0, color="k", linewidth=0.5, alpha=0.5)
    ax.set_xlabel("$\\rm{V_g\\ (V)}$")
    ax.set_ylabel("$\\rm{I_{ph}\\ (\\mu A)}$")
    ax.legend(title="Chip (material)", loc="lower right")
    fig.tight_layout()

    filename = f"Compare_IVg_photocurrent_{WAVELENGTH_NM}nm"
    out = config.get_output_path(
        filename,
        procedure="IVg",
        metadata={"has_light": True},
        special_type="photocurrent",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    plt.close(fig)
    print(f"saved {out}")


def plot_triplets_grid_1x3(
    triplets: list[Triplet], materials: dict[int, str], config: PlotConfig
) -> None:
    """1x3 grid (one column per chip), each panel matching the standalone
    triplet plots in size and inset content."""
    n = len(triplets)
    fig, axes = plt.subplots(1, n, figsize=(20 * n, 20))

    for ax, t in zip(axes, triplets):
        _draw_triplet_on_ax(ax, t, materials, show_legend=True, show_title=False)

    fig.tight_layout()

    filename = f"Compare_IVg_triplets_grid_{WAVELENGTH_NM}nm_1x{n}"
    out = config.get_output_path(
        filename,
        procedure="IVg",
        special_type="triplets",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    plt.close(fig)
    print(f"saved {out}")


def _draw_wavelength_photocurrent_overlay_on_ax(
    ax,
    chip_number: int,
    date: str,
    triplets: list[tuple[int, int, int]],
    *,
    show_legend: bool = True,
    linewidth: float = 3.7,
    responsivity: bool = False,
    device_area_um2: float | None = None,
    show_backward: bool = False,
) -> None:
    """Overlay smoothed photocurrent (I_on - I_off) vs Vg for one chip across
    several wavelengths on a single axes. One smoothed curve per triplet,
    labelled by the ON seq's `wavelength_nm`. Mirrors the per-chip overlay
    produced by scripts/plot_ivg_photocurrent_triplets.py but renders into a
    caller-supplied axes.

    When ``responsivity`` is True the y-axis is responsivity R = I_ph / P_device
    in A/W, where P_device = irradiated_power_w * (device_area_um2 / BEAM_AREA_UM2).
    The per-ON-seq optical power is read from the enriched chip history.

    When ``show_backward`` is True the descending return leg (V_max -> V_min)
    is also drawn, dashed and in the same color as the forward (solid) leg, so
    the sweep-direction hysteresis is visible. The wavelength legend stays
    clean (one entry per wavelength); a small forward/backward style legend is
    added separately."""
    hist = pl.read_parquet(_history_path(chip_number))
    hist = hist.filter((pl.col("proc") == "IVg") & (pl.col("date") == date))

    power_by_seq: dict[int, float] = {}
    if responsivity:
        if device_area_um2 is None:
            print(
                f"[warn] no device area for Alisson{chip_number}; "
                "cannot compute responsivity"
            )
            return
        enr_path = _enriched_history_path(chip_number)
        if not enr_path.exists():
            print(
                f"[warn] no enriched history for Alisson{chip_number}; "
                "cannot compute responsivity"
            )
            return
        enr = pl.read_parquet(enr_path).filter(
            (pl.col("proc") == "IVg") & (pl.col("date") == date)
        )
        power_by_seq = {
            int(r["seq"]): r["irradiated_power_w"]
            for r in enr.select(["seq", "irradiated_power_w"]).iter_rows(named=True)
        }

    for off_seq, on_seq, _off_after in triplets:
        off_row = hist.filter(pl.col("seq") == off_seq).row(0, named=True)
        on_row = hist.filter(pl.col("seq") == on_seq).row(0, named=True)
        off = read_measurement_parquet(off_row["parquet_path"])
        on = read_measurement_parquet(on_row["parquet_path"])
        wl = float(on_row["wavelength_nm"])

        vg_off = off["Vg (V)"].to_numpy()
        i_off = off["I (A)"].to_numpy()
        vg_on = on["Vg (V)"].to_numpy()
        i_on = on["I (A)"].to_numpy()

        n = min(len(vg_off), len(vg_on))
        if not np.allclose(vg_off[:n], vg_on[:n], atol=1e-6):
            print(
                f"[warn] Vg arrays not aligned for Alisson{chip_number} "
                f"wl={wl:.0f} nm; subtracting by sample index anyway"
            )

        vg = vg_on[:n]
        i_photo = (i_on[:n] - i_off[:n]) * 1e6  # µA

        if responsivity:
            power_w = power_by_seq.get(int(on_seq))
            if power_w is None or not np.isfinite(power_w) or power_w <= 0:
                print(
                    f"[warn] no optical power for Alisson{chip_number} "
                    f"seq {on_seq} (wl={wl:.0f} nm); skipping responsivity curve"
                )
                continue
            # P_device = P_beam * (A_device / A_beam); convert I_ph (µA) -> A.
            p_device_w = power_w * (device_area_um2 / BEAM_AREA_UM2)
            i_photo = (i_photo * 1e-6) / p_device_w  # A/W

        # Forward leg (V_min -> V_max), not the full first-half sweep.
        s = _forward_sweep_slice(vg)
        vg_fwd = vg[s]
        iph_fwd = i_photo[s]

        (line_full,) = ax.plot(vg_fwd, iph_fwd, linewidth=0.6, alpha=0.3)
        color = line_full.get_color()

        window, polyorder = auto_select_savgol_params(vg_fwd, iph_fwd, "auto")
        iph_smooth = np.asarray(
            savgol_filter(iph_fwd, window_length=window, polyorder=polyorder)
        )
        ax.plot(
            vg_fwd,
            iph_smooth,
            color=color,
            label=f"{int(wl)} nm",
            linewidth=linewidth,
        )

        if show_backward:
            # Return leg (V_max -> V_min), dashed, same color, no legend entry.
            sb = _backward_sweep_slice(vg)
            vg_bwd = vg[sb]
            iph_bwd = i_photo[sb]
            ax.plot(vg_bwd, iph_bwd, color=color, linewidth=0.6, alpha=0.3)
            window_b, polyorder_b = auto_select_savgol_params(vg_bwd, iph_bwd, "auto")
            iph_bwd_smooth = np.asarray(
                savgol_filter(iph_bwd, window_length=window_b, polyorder=polyorder_b)
            )
            ax.plot(
                vg_bwd,
                iph_bwd_smooth,
                color=color,
                linewidth=linewidth,
                linestyle="--",
            )

    ax.axhline(0.0, color="k", linewidth=0.5, alpha=0.5)
    ax.set_xlabel("$\\rm{V_g\\ (V)}$")
    if responsivity:
        ax.set_ylabel("$\\rm{R\\ (A/W)}$")
    else:
        ax.set_ylabel("$\\rm{I_{ph}\\ (\\mu A)}$")
    if show_legend:
        wl_legend = ax.legend(title="Wavelength", loc="best")
        if show_backward:
            # Keep the wavelength legend, add a separate solid/dashed style
            # legend so the sweep direction is unambiguous.
            from matplotlib.lines import Line2D

            ax.add_artist(wl_legend)
            style_handles = [
                Line2D([0], [0], color="0.3", linewidth=linewidth, linestyle="-"),
                Line2D([0], [0], color="0.3", linewidth=linewidth, linestyle="--"),
            ]
            ax.legend(
                style_handles,
                ["forward", "backward"],
                title="Sweep",
                loc="upper left",
            )


def plot_74_72_triplet_photocurrent_wavelength_3x2(
    triplets: list[Triplet], materials: dict[int, str], config: PlotConfig
) -> None:
    """3x2 grid for chips 74 and 72:
    row 1 — 365 nm OFF→ON→OFF triplet plots (with the two zoom insets),
    row 2 — 365 nm photocurrent subtractions (2)-(1), (3)-(2), (3)-(1),
    row 3 — multi-wavelength photocurrent overlay (365/385/405/455 nm),
            using the per-chip wavelength triplet seqs from
            plot_ivg_photocurrent_triplets.py."""
    by_chip = {t.chip_number: t for t in triplets}
    chips = [74, 72]
    missing = [c for c in chips if c not in by_chip]
    if missing:
        print(f"[warn] no 365 nm triplet for chips {missing}; skipping 3x2 grid")
        return
    wl_missing = [c for c in chips if c not in WAVELENGTH_TRIPLETS_BY_CHIP]
    if wl_missing:
        print(
            f"[warn] no wavelength triplets configured for chips {wl_missing}; "
            "skipping 3x2 grid"
        )
        return

    fig, axes = plt.subplots(3, 2, figsize=(40, 60))

    for col, chip in enumerate(chips):
        t = by_chip[chip]
        _draw_triplet_on_ax(
            axes[0, col], t, materials, show_legend=True, show_title=False
        )
        _draw_photocurrent_subtractions_on_ax(
            axes[1, col], t, materials, show_legend=True, show_title=False
        )
        wl_date, wl_triplets = WAVELENGTH_TRIPLETS_BY_CHIP[chip]
        _draw_wavelength_photocurrent_overlay_on_ax(
            axes[2, col], chip, wl_date, wl_triplets, show_legend=True
        )

    _annotate_panel_letters(axes, ["a", "b", "c", "d", "e", "f"])
    fig.tight_layout()

    filename = f"Compare_IVg_triplet_photocurrent_wavelength_3x2_7472_{WAVELENGTH_NM}nm"
    out = config.get_output_path(
        filename,
        procedure="IVg",
        special_type="triplets",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    plt.close(fig)
    print(f"saved {out}")


def plot_74_72_triplet_photocurrent_wavelength_2x3(
    triplets: list[Triplet], materials: dict[int, str], config: PlotConfig
) -> None:
    """Transpose of plot_74_72_triplet_photocurrent_wavelength_3x2 — rows are
    chips (74, 72) and columns are panel types:
      col 1 — 365 nm OFF→ON→OFF triplet (with the two zoom insets),
      col 2 — 365 nm photocurrent subtractions (2)-(1), (3)-(2), (3)-(1),
      col 3 — multi-wavelength photocurrent overlay (365/385/405/455 nm)."""
    by_chip = {t.chip_number: t for t in triplets}
    chips = [74, 72]
    missing = [c for c in chips if c not in by_chip]
    if missing:
        print(f"[warn] no 365 nm triplet for chips {missing}; skipping 2x3 grid")
        return
    wl_missing = [c for c in chips if c not in WAVELENGTH_TRIPLETS_BY_CHIP]
    if wl_missing:
        print(
            f"[warn] no wavelength triplets configured for chips {wl_missing}; "
            "skipping 2x3 grid"
        )
        return

    fig, axes = plt.subplots(2, 3, figsize=(60, 40))

    for row, chip in enumerate(chips):
        t = by_chip[chip]
        _draw_triplet_on_ax(
            axes[row, 0], t, materials, show_legend=True, show_title=False
        )
        _draw_photocurrent_subtractions_on_ax(
            axes[row, 1], t, materials, show_legend=True, show_title=False
        )
        wl_date, wl_triplets = WAVELENGTH_TRIPLETS_BY_CHIP[chip]
        _draw_wavelength_photocurrent_overlay_on_ax(
            axes[row, 2], chip, wl_date, wl_triplets, show_legend=True
        )

    _annotate_panel_letters(axes, ["a", "b", "c", "d", "e", "f"])
    fig.tight_layout()

    filename = f"Compare_IVg_triplet_photocurrent_wavelength_2x3_7472_{WAVELENGTH_NM}nm"
    out = config.get_output_path(
        filename,
        procedure="IVg",
        special_type="triplets",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    plt.close(fig)
    print(f"saved {out}")


def _annotate_panel_letters(
    axes, letters: list[str], x: float | list[float] = -0.13, *, y: float = 1.0
) -> None:
    """Stamp bold 'a', 'b', ... outside each axes, above the y-axis label.

    `x` is the axes-fraction offset of the letter; pass a list to shift
    individual panels (e.g. a panel whose y tick labels are still shown needs
    more clearance than one where they were dropped).
    `y` is the vertical position in axes coordinates, where 1 is the top edge.
    """
    flat = np.asarray(axes).ravel()
    xs = [x] * len(flat) if isinstance(x, (int, float)) else list(x)
    for ax, letter, x_off in zip(flat, letters, xs):
        ax.text(
            x_off,
            y,
            f"{letter}",
            transform=ax.transAxes,
            ha="left",
            va="bottom",
            fontweight="bold",
            fontsize=56,
        )


def plot_74_72_triplet_subs_2x2(
    triplets: list[Triplet], materials: dict[int, str], config: PlotConfig
) -> None:
    """2x2 grid for chips 72 and 74 (columns):
    row 1 — 365 nm OFF→ON→OFF triplet plots,
    row 2 — 365 nm photocurrent subtractions (2)-(1), (3)-(2), (3)-(1)."""
    by_chip = {t.chip_number: t for t in triplets}
    chips = [72, 74]
    missing = [c for c in chips if c not in by_chip]
    if missing:
        print(f"[warn] no 365 nm triplet for chips {missing}; skipping 2x2 grid")
        return

    fig, axes = plt.subplots(
        2,
        2,
        figsize=(40, 40),
        sharex=True,
        gridspec_kw={"wspace": 0.28},
    )

    for col, chip in enumerate(chips):
        t = by_chip[chip]
        _draw_triplet_on_ax(
            axes[0, col], t, materials, show_legend=True, show_title=False
        )
        _draw_photocurrent_subtractions_on_ax(
            axes[1, col], t, materials, show_legend=True, show_title=False
        )
        # Top row: drop redundant x-axis label since x is shared with row below.
        axes[0, col].set_xlabel("")
        if chip == 74:
            axes[1, col].set_ylim(top=22)

    _annotate_panel_letters(axes, ["a", "b", "c", "d"])
    fig.tight_layout()

    filename = f"Compare_IVg_triplet_subs_2x2_7274_{WAVELENGTH_NM}nm"
    out = config.get_output_path(
        filename,
        procedure="IVg",
        special_type="triplets",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    plt.close(fig)
    print(f"saved {out}")


def plot_74_72_on_off_wavelength_2x2(
    triplets: list[Triplet], materials: dict[int, str], config: PlotConfig
) -> None:
    """2x2 grid for chips 72 and 74 (columns):
    row 1 — 365 nm OFF/ON traces only (no OFF-after), with the two zoom insets
            and a legend 2 pt larger than the theme default,
    row 2 — multi-wavelength photocurrent overlay (365/385/405/455 nm)."""
    by_chip = {t.chip_number: t for t in triplets}
    chips = [72, 74]
    missing = [c for c in chips if c not in by_chip]
    if missing:
        print(f"[warn] no 365 nm triplet for chips {missing}; skipping 2x2 grid")
        return
    wl_missing = [c for c in chips if c not in WAVELENGTH_TRIPLETS_BY_CHIP]
    if wl_missing:
        print(
            f"[warn] no wavelength triplets configured for chips {wl_missing}; "
            "skipping on/off+wavelength 2x2 grid"
        )
        return

    fig, axes = plt.subplots(
        2,
        2,
        figsize=(40, 30),
        gridspec_kw={"wspace": 0.28, "height_ratios": [2, 1]},
    )

    for col, chip in enumerate(chips):
        t = by_chip[chip]
        _draw_triplet_on_ax(
            axes[0, col],
            t,
            materials,
            show_legend=True,
            show_title=False,
            include_off_after=False,
            legend_fontsize_delta=2,
        )
        wl_date, wl_triplets = WAVELENGTH_TRIPLETS_BY_CHIP[chip]
        _draw_wavelength_photocurrent_overlay_on_ax(
            axes[1, col], chip, wl_date, wl_triplets, show_legend=True, linewidth=5.7
        )

    axes[0, 1].set_ylabel("")

    # Use one photocurrent axis title and the same scale across the bottom row.
    y_lo = min(axes[1, 0].get_ylim()[0], axes[1, 1].get_ylim()[0])
    y_hi = max(axes[1, 0].get_ylim()[1], axes[1, 1].get_ylim()[1])
    axes[1, 0].set_ylim(y_lo, y_hi)
    axes[1, 1].set_ylim(y_lo, y_hi)
    axes[1, 1].tick_params(axis="y", labelleft=True)
    axes[1, 1].set_ylabel("")

    # Bottom-row y ticks every 5 µA.
    from matplotlib.ticker import MultipleLocator

    axes[1, 0].yaxis.set_major_locator(MultipleLocator(5))
    axes[1, 1].yaxis.set_major_locator(MultipleLocator(5))

    _annotate_panel_letters(axes, ["a", "b", "c", "d"])
    fig.tight_layout()

    filename = f"Compare_IVg_on_off_wavelength_2x2_7274_{WAVELENGTH_NM}nm"
    out = config.get_output_path(
        filename,
        procedure="IVg",
        special_type="triplets",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    print(f"saved {out}")

    # Also emit a PNG alongside the default PDF for this figure.
    out_png = config.get_output_path(
        f"{filename}.png",
        procedure="IVg",
        special_type="triplets",
        create_dirs=True,
    )
    fig.savefig(out_png, dpi=config.dpi)
    print(f"saved {out_png}")
    plt.close(fig)


def plot_74_72_on_off_responsivity_2x2(
    triplets: list[Triplet], materials: dict[int, str], config: PlotConfig
) -> None:
    """Responsivity twin of `plot_74_72_on_off_wavelength_2x2` — identical top
    row, but the bottom row plots responsivity R = I_ph / P_device (A/W)
    instead of photocurrent."""
    by_chip = {t.chip_number: t for t in triplets}
    chips = [72, 74]
    missing = [c for c in chips if c not in by_chip]
    if missing:
        print(f"[warn] no 365 nm triplet for chips {missing}; skipping 2x2 grid")
        return
    wl_missing = [c for c in chips if c not in WAVELENGTH_TRIPLETS_BY_CHIP]
    if wl_missing:
        print(
            f"[warn] no wavelength triplets configured for chips {wl_missing}; "
            "skipping on/off+responsivity 2x2 grid"
        )
        return
    areas = _device_areas_um2()
    area_missing = [c for c in chips if c not in areas]
    if area_missing:
        print(
            f"[warn] no flake_area_um2 for chips {area_missing}; "
            "skipping on/off+responsivity 2x2 grid"
        )
        return

    fig, axes = plt.subplots(
        2,
        2,
        figsize=(40, 30),
        gridspec_kw={"wspace": 0.28, "height_ratios": [2, 1]},
    )

    for col, chip in enumerate(chips):
        t = by_chip[chip]
        _draw_triplet_on_ax(
            axes[0, col],
            t,
            materials,
            show_legend=True,
            show_title=False,
            include_off_after=False,
            legend_fontsize_delta=2,
        )
        wl_date, wl_triplets = WAVELENGTH_TRIPLETS_BY_CHIP[chip]
        _draw_wavelength_photocurrent_overlay_on_ax(
            axes[1, col],
            chip,
            wl_date,
            wl_triplets,
            show_legend=True,
            linewidth=5.7,
            responsivity=True,
            device_area_um2=areas[chip],
        )

    # Share y across the bottom (responsivity) row: common limits, and drop the
    # right panel's redundant y tick labels + label.
    y_lo = min(axes[1, 0].get_ylim()[0], axes[1, 1].get_ylim()[0])
    y_hi = max(axes[1, 0].get_ylim()[1], axes[1, 1].get_ylim()[1])
    axes[1, 0].set_ylim(y_lo, y_hi)
    axes[1, 1].set_ylim(y_lo, y_hi)
    axes[1, 1].tick_params(labelleft=False)
    axes[1, 1].set_ylabel("")

    _annotate_panel_letters(axes, ["a", "b", "c", "d"])
    fig.tight_layout()

    filename = f"Compare_IVg_on_off_responsivity_2x2_7274_{WAVELENGTH_NM}nm"
    out = config.get_output_path(
        filename,
        procedure="IVg",
        special_type="triplets",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    print(f"saved {out}")

    # Also emit a PNG alongside the default PDF for this figure.
    out_png = config.get_output_path(
        f"{filename}.png",
        procedure="IVg",
        special_type="triplets",
        create_dirs=True,
    )
    fig.savefig(out_png, dpi=config.dpi)
    print(f"saved {out_png}")
    plt.close(fig)


def plot_74_72_on_off_responsivity_fwd_bwd_2x2(
    triplets: list[Triplet], materials: dict[int, str], config: PlotConfig
) -> None:
    """Forward+backward twin of `plot_74_72_on_off_responsivity_2x2` — identical
    top OFF/ON row, but the bottom responsivity row draws both sweep legs:
    forward (V_min -> V_max) solid and backward (V_max -> V_min) dashed, same
    color per wavelength. Written to a distinct filename; the original
    responsivity 2x2 figure is left unchanged."""
    by_chip = {t.chip_number: t for t in triplets}
    chips = [72, 74]
    missing = [c for c in chips if c not in by_chip]
    if missing:
        print(f"[warn] no 365 nm triplet for chips {missing}; skipping 2x2 grid")
        return
    wl_missing = [c for c in chips if c not in WAVELENGTH_TRIPLETS_BY_CHIP]
    if wl_missing:
        print(
            f"[warn] no wavelength triplets configured for chips {wl_missing}; "
            "skipping on/off+responsivity fwd/bwd 2x2 grid"
        )
        return
    areas = _device_areas_um2()
    area_missing = [c for c in chips if c not in areas]
    if area_missing:
        print(
            f"[warn] no flake_area_um2 for chips {area_missing}; "
            "skipping on/off+responsivity fwd/bwd 2x2 grid"
        )
        return

    fig, axes = plt.subplots(
        2,
        2,
        figsize=(40, 30),
        gridspec_kw={"wspace": 0.28, "height_ratios": [2, 1]},
    )

    for col, chip in enumerate(chips):
        t = by_chip[chip]
        _draw_triplet_on_ax(
            axes[0, col],
            t,
            materials,
            show_legend=True,
            show_title=False,
            include_off_after=False,
            legend_fontsize_delta=2,
        )
        wl_date, wl_triplets = WAVELENGTH_TRIPLETS_BY_CHIP[chip]
        _draw_wavelength_photocurrent_overlay_on_ax(
            axes[1, col],
            chip,
            wl_date,
            wl_triplets,
            show_legend=True,
            linewidth=5.7,
            responsivity=True,
            device_area_um2=areas[chip],
            show_backward=True,
        )

    # Share y across the bottom (responsivity) row: common limits, and drop the
    # right panel's redundant y tick labels + label.
    y_lo = min(axes[1, 0].get_ylim()[0], axes[1, 1].get_ylim()[0])
    y_hi = max(axes[1, 0].get_ylim()[1], axes[1, 1].get_ylim()[1])
    axes[1, 0].set_ylim(y_lo, y_hi)
    axes[1, 1].set_ylim(y_lo, y_hi)
    axes[1, 1].tick_params(labelleft=False)
    axes[1, 1].set_ylabel("")

    _annotate_panel_letters(axes, ["a", "b", "c", "d"])
    fig.tight_layout()

    filename = f"Compare_IVg_on_off_responsivity_fwd_bwd_2x2_7274_{WAVELENGTH_NM}nm"
    out = config.get_output_path(
        filename,
        procedure="IVg",
        special_type="triplets",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    print(f"saved {out}")

    # Also emit a PNG alongside the default PDF for this figure.
    out_png = config.get_output_path(
        f"{filename}.png",
        procedure="IVg",
        special_type="triplets",
        create_dirs=True,
    )
    fig.savefig(out_png, dpi=config.dpi)
    print(f"saved {out_png}")
    plt.close(fig)


def plot_chip_photocurrent_wavelength(
    chip_number: int, materials: dict[int, str], config: PlotConfig
) -> None:
    """Single-panel multi-wavelength photocurrent overlay for one chip —
    standalone version of panels (c) and (f) in the 2x3 grid."""
    if chip_number not in WAVELENGTH_TRIPLETS_BY_CHIP:
        print(
            f"[warn] no wavelength triplets configured for chip {chip_number}; "
            "skipping standalone wavelength overlay"
        )
        return

    wl_date, wl_triplets = WAVELENGTH_TRIPLETS_BY_CHIP[chip_number]

    fig, ax = plt.subplots(figsize=(20, 20))
    _draw_wavelength_photocurrent_overlay_on_ax(
        ax, chip_number, wl_date, wl_triplets, show_legend=True
    )
    fig.tight_layout()

    filename = f"Alisson{chip_number}_IVg_photocurrent_wavelength_{wl_date}"
    out = config.get_output_path(
        filename,
        chip_number=chip_number,
        procedure="IVg",
        metadata={"has_light": True},
        special_type="photocurrent",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    plt.close(fig)
    print(f"saved {out}")


def plot_chip_responsivity_wavelength(
    chip_number: int, materials: dict[int, str], config: PlotConfig
) -> None:
    """Single-panel multi-wavelength responsivity overlay for one chip."""
    if chip_number not in WAVELENGTH_TRIPLETS_BY_CHIP:
        print(
            f"[warn] no wavelength triplets configured for chip {chip_number}; "
            "skipping standalone responsivity overlay"
        )
        return
    areas = _device_areas_um2()
    if chip_number not in areas:
        print(
            f"[warn] no flake_area_um2 for chip {chip_number}; "
            "skipping standalone responsivity overlay"
        )
        return

    wl_date, wl_triplets = WAVELENGTH_TRIPLETS_BY_CHIP[chip_number]

    fig, ax = plt.subplots(figsize=(20, 20))
    _draw_wavelength_photocurrent_overlay_on_ax(
        ax,
        chip_number,
        wl_date,
        wl_triplets,
        show_legend=True,
        responsivity=True,
        device_area_um2=areas[chip_number],
    )
    fig.tight_layout()

    filename = f"Alisson{chip_number}_IVg_responsivity_wavelength_{wl_date}"
    out = config.get_output_path(
        filename,
        chip_number=chip_number,
        procedure="IVg",
        metadata={"has_light": True},
        special_type="photocurrent",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    plt.close(fig)
    print(f"saved {out}")


def plot_74_72_photocurrent_wavelength_1x2(
    materials: dict[int, str], config: PlotConfig
) -> None:
    """1x2 grid: multi-wavelength photocurrent overlay for chips 72 and 74."""
    chips = [72, 74]
    wl_missing = [c for c in chips if c not in WAVELENGTH_TRIPLETS_BY_CHIP]
    if wl_missing:
        print(
            f"[warn] no wavelength triplets configured for chips {wl_missing}; "
            "skipping 1x2 wavelength grid"
        )
        return

    fig, axes = plt.subplots(1, 2, figsize=(40, 20), gridspec_kw={"wspace": 0.28})

    for col, chip in enumerate(chips):
        wl_date, wl_triplets = WAVELENGTH_TRIPLETS_BY_CHIP[chip]
        _draw_wavelength_photocurrent_overlay_on_ax(
            axes[col], chip, wl_date, wl_triplets, show_legend=True
        )

    _annotate_panel_letters(axes, ["a", "b"])
    fig.tight_layout()

    filename = f"Compare_IVg_photocurrent_wavelength_1x2_7274"
    out = config.get_output_path(
        filename,
        procedure="IVg",
        metadata={"has_light": True},
        special_type="photocurrent",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    plt.close(fig)
    print(f"saved {out}")


def _draw_photocurrent_gm_on_ax(
    ax,
    triplet: Triplet,
    *,
    show_legend: bool = True,
    linewidth: float = 5.7,
    legend_fontsize_delta: int = 2,
) -> None:
    """Normalized 365 nm photocurrent and dark transconductance on one axes.

    Both traces are taken on the forward leg (V_min -> V_max), Savitzky-Golay
    smoothed with the same auto-selected window used elsewhere in this script,
    and divided by their own peak absolute value so only the *shape* — and the
    Vg positions of the extrema — are compared. I_ph is (I_on - I_off) at
    365 nm; g_m = dI/dVg of the LED OFF (dark) sweep that precedes it.
    """
    hist = pl.read_parquet(_history_path(triplet.chip_number))
    hist = hist.filter((pl.col("proc") == "IVg") & (pl.col("date") == triplet.date))

    off = _load_seq(hist, triplet.off_before)
    on = _load_seq(hist, triplet.on)

    vg_off = off["Vg (V)"].to_numpy()
    i_off = off["I (A)"].to_numpy()
    vg_on = on["Vg (V)"].to_numpy()
    i_on = on["I (A)"].to_numpy()

    # --- photocurrent (forward leg, smoothed, normalized) ---
    n = min(len(vg_off), len(vg_on))
    if not np.allclose(vg_off[:n], vg_on[:n], atol=1e-6):
        print(
            f"[warn] Vg arrays not aligned for Alisson{triplet.chip_number} "
            f"{WAVELENGTH_NM} nm; subtracting by sample index anyway"
        )
    vg = vg_on[:n]
    i_photo = (i_on[:n] - i_off[:n]) * 1e6  # µA
    s = _forward_sweep_slice(vg)
    vg_fwd, iph_fwd = vg[s], i_photo[s]
    window, polyorder = auto_select_savgol_params(vg_fwd, iph_fwd, "auto")
    iph_smooth = np.asarray(
        savgol_filter(iph_fwd, window_length=window, polyorder=polyorder)
    )
    iph_peak = float(np.max(np.abs(iph_smooth)))
    if iph_peak <= 0:
        print(f"[warn] flat photocurrent for Alisson{triplet.chip_number}; skipping")
        return

    # --- dark transconductance (same forward leg, normalized) ---
    s_off = _forward_sweep_slice(vg_off)
    vg_off_fwd, i_off_fwd = vg_off[s_off], i_off[s_off] * 1e6  # µA
    window_g, polyorder_g = auto_select_savgol_params(vg_off_fwd, i_off_fwd, "auto")
    gm = _savgol_derivative_corrected(
        vg_off_fwd, i_off_fwd, window_length=window_g, polyorder=polyorder_g
    )
    gm_peak = float(np.max(np.abs(gm)))
    if gm_peak <= 0:
        print(f"[warn] flat transconductance for Alisson{triplet.chip_number}; skipping")
        return

    ax.plot(
        vg_fwd,
        iph_smooth / iph_peak,
        linewidth=linewidth,
        label=f"$\\rm{{I_{{ph}}}}$ ({WAVELENGTH_NM} nm)",
    )
    ax.plot(
        vg_off_fwd,
        gm / gm_peak,
        linewidth=linewidth,
        linestyle="--",
        label="$\\rm{g_m}$ (LED OFF)",
    )

    ax.set_xlabel("$\\rm{V_g\\ (V)}$")
    ax.set_ylabel("Normalized $\\rm{I_{ph}}$, $\\rm{g_m}$")
    if show_legend:
        legend_fontsize = plt.rcParams["legend.fontsize"] + legend_fontsize_delta
        ax.legend(loc="best", fontsize=legend_fontsize)


def plot_74_72_photocurrent_gm_1x2(
    triplets: list[Triplet], materials: dict[int, str], config: PlotConfig
) -> None:
    """1x2 grid for chips 72 and 74: normalized 365 nm photocurrent overlaid on
    the normalized dark transconductance, so the Vg positions of the I_ph and
    g_m extrema can be compared directly."""
    by_chip = {t.chip_number: t for t in triplets}
    chips = [72, 74]
    missing = [c for c in chips if c not in by_chip]
    if missing:
        print(f"[warn] no {WAVELENGTH_NM} nm triplet for chips {missing}; skipping 1x2 gm grid")
        return

    fig, axes = plt.subplots(1, 2, figsize=(36, 16), gridspec_kw={"wspace": 0.13})

    for col, chip in enumerate(chips):
        _draw_photocurrent_gm_on_ax(axes[col], by_chip[chip], show_legend=True)
        # 4:3 (width:height) plot box, independent of the figure aspect / margins.
        axes[col].set_box_aspect(3 / 4)

    # Both panels are normalized to ±1 — share limits and drop the right
    # panel's redundant y tick labels + label.
    y_lo = min(axes[0].get_ylim()[0], axes[1].get_ylim()[0])
    y_hi = max(axes[0].get_ylim()[1], axes[1].get_ylim()[1])
    for ax in axes:
        ax.set_ylim(y_lo, y_hi)
    axes[1].tick_params(labelleft=False)
    axes[1].set_ylabel("")

    _annotate_panel_letters(axes, ["a", "b"], x=[-0.20, -0.07])
    fig.tight_layout(w_pad=0.9)

    filename = f"Compare_IVg_photocurrent_gm_norm_1x2_7274_{WAVELENGTH_NM}nm"
    out = config.get_output_path(
        filename,
        procedure="IVg",
        metadata={"has_light": True},
        special_type="photocurrent",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    plt.close(fig)
    print(f"saved {out}")


def plot_74_72_photocurrent_gm_1x2_square(
    triplets: list[Triplet], materials: dict[int, str], config: PlotConfig
) -> None:
    """1x2 grid for chips 72 and 74 with square subplots: normalized 365 nm
    photocurrent overlaid on normalized dark transconductance."""
    by_chip = {t.chip_number: t for t in triplets}
    chips = [72, 74]
    missing = [c for c in chips if c not in by_chip]
    if missing:
        print(f"[warn] no {WAVELENGTH_NM} nm triplet for chips {missing}; skipping 1x2 square gm grid")
        return

    fig, axes = plt.subplots(1, 2, figsize=(32, 16), gridspec_kw={"wspace": 0.18})

    for col, chip in enumerate(chips):
        _draw_photocurrent_gm_on_ax(axes[col], by_chip[chip], show_legend=True)
        axes[col].set_box_aspect(1)

    y_lo = min(axes[0].get_ylim()[0], axes[1].get_ylim()[0])
    y_hi = max(axes[0].get_ylim()[1], axes[1].get_ylim()[1])
    for ax in axes:
        ax.set_ylim(y_lo, y_hi)
    axes[1].tick_params(axis="y", labelleft=True)
    axes[1].set_ylabel("")

    _annotate_panel_letters(axes, ["a", "b"], x=[-0.20, -0.07], y=1.025)
    fig.tight_layout(w_pad=0.9)

    filename = f"Compare_IVg_photocurrent_gm_norm_1x2_sq_7274_{WAVELENGTH_NM}nm"
    out = config.get_output_path(
        filename,
        procedure="IVg",
        metadata={"has_light": True},
        special_type="photocurrent",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    plt.close(fig)
    print(f"saved {out}")


def plot_photocurrent_gm_1x3_square(
    triplets: list[Triplet], materials: dict[int, str], config: PlotConfig
) -> None:
    """1x3 grid (72, 74, 75) with square subplots: normalized 365 nm
    photocurrent overlaid on normalized dark transconductance."""
    by_chip = {t.chip_number: t for t in triplets}
    chips = [72, 74, 75]
    missing = [c for c in chips if c not in by_chip]
    if missing:
        print(
            f"[warn] no {WAVELENGTH_NM} nm triplet for chips {missing}; "
            "skipping 1x3 square gm grid"
        )
        return

    fig, axes = plt.subplots(1, 3, figsize=(48, 16), gridspec_kw={"wspace": 0.18})

    for col, chip in enumerate(chips):
        _draw_photocurrent_gm_on_ax(axes[col], by_chip[chip], show_legend=True)
        axes[col].set_box_aspect(1)

    y_lo = min(ax.get_ylim()[0] for ax in axes)
    y_hi = max(ax.get_ylim()[1] for ax in axes)
    for ax in axes:
        ax.set_ylim(y_lo, y_hi)
    for ax in axes[1:]:
        ax.tick_params(labelleft=False)
        ax.set_ylabel("")

    _annotate_panel_letters(axes, ["a", "b", "c"], x=[-0.20, -0.07, -0.07])
    fig.tight_layout(w_pad=0.9)

    filename = f"Compare_IVg_photocurrent_gm_norm_1x3_sq_727475_{WAVELENGTH_NM}nm"
    out = config.get_output_path(
        filename,
        procedure="IVg",
        metadata={"has_light": True},
        special_type="photocurrent",
        create_dirs=True,
    )
    fig.savefig(out, dpi=config.dpi)
    plt.close(fig)
    print(f"saved {out}")


def main() -> None:
    config = PlotConfig()
    set_plot_style(config.theme)

    materials = _load_materials()

    triplets = [t for t in TRIPLETS if _triplet_available(t)]
    if not triplets:
        print("[error] no triplets with complete IVg seqs; nothing to plot")
        return

    for t in triplets:
        plot_chip_triplet(t, materials, config)
        plot_chip_photocurrent_subtractions(t, materials, config)

    plot_photocurrent_overlay(triplets, materials, config)
    plot_triplets_grid_1x3(triplets, materials, config)
    plot_74_72_triplet_photocurrent_wavelength_3x2(triplets, materials, config)
    plot_74_72_triplet_photocurrent_wavelength_2x3(triplets, materials, config)
    plot_74_72_triplet_subs_2x2(triplets, materials, config)
    plot_74_72_on_off_wavelength_2x2(triplets, materials, config)
    plot_74_72_on_off_responsivity_2x2(triplets, materials, config)
    plot_74_72_on_off_responsivity_fwd_bwd_2x2(triplets, materials, config)
    plot_74_72_photocurrent_wavelength_1x2(materials, config)
    plot_74_72_photocurrent_gm_1x2(triplets, materials, config)
    plot_74_72_photocurrent_gm_1x2_square(triplets, materials, config)
    plot_photocurrent_gm_1x3_square(triplets, materials, config)
    for chip in (74, 72, 75):
        plot_chip_photocurrent_wavelength(chip, materials, config)
        plot_chip_responsivity_wavelength(chip, materials, config)


if __name__ == "__main__":
    main()
