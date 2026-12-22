import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, Point, box

from core import stop_access as sa
from core import transit_stops as ts
from core.walk_network import WalkNetwork

CRS = "EPSG:32635"


def _network(*lines):
    return WalkNetwork.from_lines(gpd.GeoDataFrame(geometry=[LineString(c) for c in lines], crs=CRS), CRS)


def _points(*xy):
    return gpd.GeoSeries([Point(p) for p in xy], crs=CRS)


def test_nearest_equals_the_minimum_over_single_searches():
    rng = np.random.default_rng(5)
    nodes = rng.uniform(0, 900, (30, 2)).round(1)
    pairs = [(i, i + 1) for i in range(29)] + [(i, j) for i in range(30) for j in range(i) if rng.random() < 0.08]
    network = _network(*[(nodes[i], nodes[j]) for i, j in pairs])
    origins, targets = _points(*nodes[:4]), _points(*rng.uniform(0, 900, (40, 2)))
    best = np.full(40, np.inf)
    for index, distance in network.distances(origins, targets, 700):
        best[index] = np.minimum(best[index], distance)
    assert np.isinf(best).any() and np.isfinite(best).any()
    np.testing.assert_allclose(network.nearest(origins, targets, 700), best)


def test_no_stop_means_everyone_is_out_of_reach():
    assert np.isinf(_network([(0, 0), (2000, 0)]).nearest(_points(), _points((10, 0)), 500)).all()


def _cells(rows):
    return gpd.GeoDataFrame(pd.DataFrame(rows, columns=["nufus", "lst", "mahalle_adi"]).assign(ilce_adi="İ"),
                            geometry=[Point(x, 0) for x in (0, 300, 600, 1500)], crs=CRS)


def test_far_and_hot_population_is_counted_in_people():
    cells = _cells([(100.0, 40, "A"), (100.0, 41, "A"), (50.0, 44, "B"), (50.0, 39, "B")])
    network = _network([(0, 0), (3000, 0)])
    measured, summary = sa.measure_access(cells, _points((0, 0)), _points((0, 0), (1500, 0)), network)
    assert measured["yurume_m"].tolist() == pytest.approx([0, 300, 600, 1500])
    assert summary["uzak_nufus_payi"] == {"300": 0.3333, "400": 0.3333, "500": 0.3333}
    assert summary["her_durak_uzak_nufus_payi"] == pytest.approx(50 / 300, abs=1e-4)
    # Ortanca 40 °C; uzaktaki iki hücreden yalnızca 44 °C olan sıcaktır.
    assert summary["uzak_ve_sicak_nufus"] == 50
    assert summary["uzaktakilerin_sicaktaki_payi"] == 0.5
    assert summary["lst_farki_uzak_yakin"] == pytest.approx(41.5 - 40.5)
    table = sa.neighbourhood_table(measured)
    assert table["mahalle_adi"].tolist() == ["B", "A"]
    assert table.loc[0, ["nufus", "uzak_nufus", "uzak_ve_sicak_nufus"]].tolist() == [100, 100, 50]
    assert table["nufus"].sum() == 300


def test_population_cells_cover_the_whole_road_and_keep_the_density():
    roads = gpd.GeoDataFrame({"nufus_yogunlugu": [10_000.0, None], "lst_mean_2026": [42.0, 50.0], "mahalle_adi": ["M", "N"],
                              "ilce_adi": ["İ", "İ"]},
                             geometry=[LineString([(50, 50), (1950, 50)]), LineString([(50, 5050), (950, 5050)])], crs=CRS)
    cells = sa.population_cells(roads, "2026", 100)
    assert cells.geometry.y.max() < 1000
    assert cells["nufus"].to_numpy() == pytest.approx(100.0)
    assert (cells["lst"] == 42).all()
    assert cells.loc[cells.geometry.y == 50, "geometry"].x.max() >= 1950
    # Sanayi alanındaki binalara düşen nüfus konut sayılmaz.
    factory = gpd.GeoDataFrame(geometry=[box(1000, -500, 3000, 500)], crs=CRS).to_crs("EPSG:4326")
    lived_in = sa.population_cells(roads, "2026", 100, factory)
    assert lived_in.geometry.x.max() < 1000
    assert len(lived_in) == (cells.geometry.x < 1000).sum()


def _tags(**tags):
    return ",".join(f'"{k}"=>"{v}"' for k, v in tags.items())


def test_plain_stations_count_only_where_suburban_rail_is_frequent(monkeypatch):
    points = gpd.GeoDataFrame({"other_tags": [_tags(railway="tram_stop"), _tags(railway="station", station="subway"),
                                              _tags(railway="station"), _tags(railway="signal"),
                                              _tags(railway="station", station="miniature")]},
                              geometry=[Point(i, 0) for i in range(5)], crs="EPSG:4326")
    monkeypatch.setattr(sa.pyogrio, "read_dataframe", lambda *a, **k: points.copy())
    assert sa.load_rail_stops("x", (0, 0, 1, 1), suburban=False).geometry.x.tolist() == [0, 1]
    assert sa.load_rail_stops("x", (0, 0, 1, 1), suburban=True).geometry.x.tolist() == [0, 1, 2]


def test_coverage_curve_counts_shared_cells_once():
    curve = ts.coverage_curve([1, 0, 2], [np.array([0, 1]), np.array([1, 2]), np.array([2])], np.array([10.0, 20, 30, 40]))
    assert curve == {"talep_payi": {}, "butun_adaylar": 0.6, "talebin_yarisi_icin": 1}
