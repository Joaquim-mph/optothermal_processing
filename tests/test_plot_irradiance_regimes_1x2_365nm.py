import pytest
from matplotlib.figure import Figure

from scripts.power_sweeps import plot_irradiance_regimes_1x2_365nm as plot


@pytest.mark.parametrize(("quantity", "exponent"), [("responsivity", 3), ("photoresponse", None)])
def test_irradiance_regimes_right_panel_scale(monkeypatch, tmp_path, quantity, exponent):
    def draw_panel(ax, *args):
        ax.set_yscale("log")
        ax.plot([3, 6], [100, 2_000])

    saved_figures = []
    monkeypatch.setattr(plot, "plot_panel", draw_panel)
    monkeypatch.setattr(plot, "load_histories", lambda session: {})
    monkeypatch.setattr(Figure, "savefig", lambda fig, *args, **kwargs: saved_figures.append(fig))

    plot.build_figure(plot.PlotConfig(output_dir=tmp_path), quantity, quantity, exponent)

    left, right = saved_figures[0].axes
    assert left.get_ylim() == right.get_ylim()
    left_labels = [tick.get_text() for tick in left.get_yticklabels()]
    right_labels = [tick.get_text() for tick in right.get_yticklabels()]
    right_annotations = [label.get_text() for label in right.texts]
    if quantity == "responsivity":
        assert "0.1" in left_labels
        assert right_labels == left_labels
        assert "e3" in right_annotations
    else:
        assert not right_labels
        assert right_annotations == ["b"]
