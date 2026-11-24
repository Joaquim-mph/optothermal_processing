from types import SimpleNamespace

import matplotlib.pyplot as plt
import polars as pl
from matplotlib.font_manager import font_scalings

from scripts.parameter_extractions_viz import visualize_ivg_cnp_alisson74 as plot


def test_cnp_legend_font_and_voltage_labels(monkeypatch, tmp_path):
    measurement = tmp_path / "measurement.parquet"
    pl.DataFrame({"Vg (V)": [-1.0, 2.0], "I (A)": [2e-6, 3e-6]}).write_parquet(
        measurement
    )
    row = {
        "parquet_path": measurement,
        "run_id": "test-sweep",
        "chip_number": 74,
        "chip_group": "Alisson",
        "seq": 1,
        "vds_v": 0.1,
    }
    voltages = {"forward": -0.439, "backward": 1.382, "average": 0.47}
    metrics = {
        direction: SimpleNamespace(value_float=voltage, value_json="{}")
        for direction, voltage in voltages.items()
    }
    monkeypatch.setattr(plot, "_run_three_extractors", lambda df, metadata: metrics)

    def check_figure(*args, **kwargs):
        ax = plt.gca()
        labels = ax.get_legend().get_texts()
        assert [label.get_text() for label in labels] == [
            "IVg",
            "CNP forward: -0.43 V",
            "CNP backward: 1.39 V",
            "CNP average: 0.47 V",
        ]
        previous_size = plt.rcParams["font.size"] * font_scalings["small"] + 4.0
        assert all(label.get_fontsize() == previous_size + 2.0 for label in labels)
        assert [line.get_xdata()[0] for line in ax.lines[1:]] == list(voltages.values())

    monkeypatch.setattr(plt, "savefig", check_figure)
    with plt.rc_context():
        plot._plot_one(row, plot.PlotConfig(), tmp_path / "sweep.pdf")
