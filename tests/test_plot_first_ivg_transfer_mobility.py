from importlib import import_module

import matplotlib.pyplot as plt
import numpy as np
import pytest

plot = import_module("scripts.IVg Analysis.plot_first_ivg_transfer_mobility_hbn_vs_biotite")


@pytest.mark.parametrize(
    ("builder", "show_right_y_labels"),
    [(plot.plot_mobility_1x2_square, True), (plot.plot_mobility_1x2, False)],
)
def test_mobility_panel_scales(monkeypatch, builder, show_right_y_labels):
    def chip_curves(chip_number, material, gm):
        vg = np.array([-1.0, 0.0, 1.0])
        return plot.ChipCurves(
            chip_number=chip_number,
            material=material,
            seq=1,
            date="2026-01-01",
            vds_v=0.1,
            legs={"forward": (vg, np.zeros_like(vg), np.array(gm))},
            cnps={},
            mu_factor=1e4,
        )

    def check_axes(fig, config, filename):
        try:
            left, right = fig.axes
            assert left.get_ylim() == right.get_ylim()
            assert left.get_ylabel()
            assert right.get_ylabel() == (left.get_ylabel() if show_right_y_labels else "")
            left_labels = [tick.get_text() for tick in left.get_yticklabels()]
            right_labels = [tick.get_text() for tick in right.get_yticklabels()]
            assert left_labels
            assert right_labels == (left_labels if show_right_y_labels else [])
        finally:
            plt.close(fig)

    monkeypatch.setattr(plot, "_save", check_axes)
    builder(
        [chip_curves(67, "hBN", [-2.0, 0.0, 1.0])],
        [chip_curves(74, "biotite", [-1.0, 0.0, 3.0])],
        plot.PlotConfig(),
    )
