from importlib import import_module

from matplotlib.figure import Figure

plot = import_module("scripts.IVg Analysis.plot_ivg_365nm_triplet_compare")


def test_on_off_wavelength_axis_labels(monkeypatch, tmp_path):
    def draw_triplet(ax, *args, **kwargs):
        ax.set_xlabel("Gate voltage (V)")
        ax.set_ylabel("Drain current (µA)")

    def draw_photocurrent(ax, chip_number, *args, **kwargs):
        ax.set_ylim({72: (-3, 2), 74: (-12, 8)}[chip_number])
        ax.set_ylabel("Photocurrent (µA)")

    saved_figures = []
    monkeypatch.setattr(plot, "_draw_triplet_on_ax", draw_triplet)
    monkeypatch.setattr(plot, "_draw_wavelength_photocurrent_overlay_on_ax", draw_photocurrent)
    monkeypatch.setattr(Figure, "savefig", lambda fig, *args, **kwargs: saved_figures.append(fig))

    plot.plot_74_72_on_off_wavelength_2x2(
        plot.TRIPLETS, {}, plot.PlotConfig(output_dir=tmp_path)
    )

    panel_a, panel_b, panel_c, panel_d = saved_figures[0].axes
    assert panel_a.get_ylabel() == "Drain current (µA)"
    assert panel_b.get_ylabel() == ""
    assert panel_b.get_xlabel() == "Gate voltage (V)"
    assert panel_b.get_yticklabels()
    assert panel_c.get_ylim() == panel_d.get_ylim() == (-12, 8)
    labels_c = [tick.get_text() for tick in panel_c.get_yticklabels()]
    labels_d = [tick.get_text() for tick in panel_d.get_yticklabels()]
    assert labels_c
    assert labels_d == labels_c


def test_square_photocurrent_gm_panel_labels(monkeypatch, tmp_path):
    def draw_photocurrent_gm(ax, triplet, **kwargs):
        ax.set_ylim({72: (-1.1, 0.9), 74: (-0.9, 1.1)}[triplet.chip_number])

    saved_figures = []
    monkeypatch.setattr(plot, "_draw_photocurrent_gm_on_ax", draw_photocurrent_gm)
    monkeypatch.setattr(Figure, "savefig", lambda fig, *args, **kwargs: saved_figures.append(fig))

    plot.plot_74_72_photocurrent_gm_1x2_square(
        plot.TRIPLETS, {}, plot.PlotConfig(output_dir=tmp_path)
    )

    left, right = saved_figures[0].axes
    assert left.get_ylim() == right.get_ylim() == (-1.1, 1.1)
    left_labels = [tick.get_text() for tick in left.get_yticklabels()]
    right_labels = [tick.get_text() for tick in right.get_yticklabels()]
    assert left_labels
    assert right_labels == left_labels
    left_letter, = left.texts
    right_letter, = right.texts
    assert (left_letter.get_text(), right_letter.get_text()) == ("a", "b")
    assert left_letter.get_position()[1] == right_letter.get_position()[1] > 1
