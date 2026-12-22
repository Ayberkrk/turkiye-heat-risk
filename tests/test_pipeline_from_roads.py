import geopandas as gpd
import pytest
from shapely.geometry import LineString

import pipeline


def _prepare(monkeypatch, tmp_path, columns):
    gpd.GeoDataFrame({c: [40.0] for c in columns}, geometry=[LineString([(27, 38), (27.1, 38)])],
                     crs="EPSG:4326").to_file(tmp_path / "roads_timeseries.geojson", driver="GeoJSON")
    monkeypatch.setattr(pipeline, "city_data_proc", lambda city_id: tmp_path)

    def satellite(*args, **kwargs):
        raise AssertionError("uydu adımı çalışmamalı")

    for step in ("fetch_landsat_scenes", "build_lst_ndvi_mosaic", "compute_road_risk_timeseries"):
        monkeypatch.setattr(pipeline, step, satellite)


def test_from_roads_skips_every_satellite_step(monkeypatch, tmp_path):
    _prepare(monkeypatch, tmp_path, ["lst_mean_2020", "lst_mean_2026"])
    seen = []
    monkeypatch.setattr(pipeline, "compute_heat_vulnerability_index", lambda config, years, roads, **k: seen.append(len(roads)))
    monkeypatch.setattr(pipeline, "build_hvi_map", lambda *a, **k: tmp_path / "harita.html")
    assert pipeline.run("izmir", ["2020", "2026"], "2026", False, uncertainty_runs=0, export=False,
                        from_roads=True) == tmp_path / "harita.html"
    assert seen == [1]


def test_from_roads_refuses_a_year_that_was_never_measured(monkeypatch, tmp_path):
    _prepare(monkeypatch, tmp_path, ["lst_mean_2026"])
    with pytest.raises(SystemExit, match="2020"):
        pipeline.run("izmir", ["2020", "2026"], "2026", False, from_roads=True)
