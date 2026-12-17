from scripts.power_sweeps import plot_it_sequential_and_powerlaw_67_75may14_365nm as plot


def test_only_irradiance_overlay_uses_custom_shading_opacity(monkeypatch):
    opacity_by_filename = {}

    def record_opacity(config, *args, filename, **kwargs):
        opacity_by_filename[filename] = config.light_window_alpha

    monkeypatch.setattr(plot, "set_plot_style", lambda theme: None)
    monkeypatch.setattr(plot, "CHIPS", [])
    monkeypatch.setattr(plot.pl, "read_parquet", lambda path: plot.pl.DataFrame())
    for builder in (
        "build_figure",
        "build_powerlaw_only_figure",
        "build_responsivity_only_figure",
        "build_overlay_figure",
    ):
        monkeypatch.setattr(plot, builder, record_opacity)

    plot.main()

    irradiance_overlay = "Alisson67_75may14_corrected_overlay_holes_365nm_1x2_irradiance"
    assert opacity_by_filename.pop(irradiance_overlay) == 0.25
    assert set(opacity_by_filename.values()) == {0.15}
