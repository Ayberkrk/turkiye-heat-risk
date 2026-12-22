import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import LineString, Point

from core import walk_network as wn

CRS = "EPSG:32635"


def _network(*lines):
    return wn.WalkNetwork.from_lines(gpd.GeoDataFrame(geometry=[LineString(c) for c in lines], crs=CRS), CRS)


def _points(*xy):
    return gpd.GeoSeries([Point(p) for p in xy], crs=CRS)


@pytest.mark.parametrize("highway, tags, expected", [
    ("residential", None, True), ("steps", None, True), ("motorway", None, False), ("construction", None, False),
    ("service", '"access"=>"private"', False), ("service", '"access"=>"private","foot"=>"yes"', True),
    ("primary", '"foot"=>"no"', False), (None, None, False),
])
def test_walkable_tags(highway, tags, expected):
    assert wn.is_walkable(highway, tags) is expected


def test_river_with_one_bridge_forces_a_detour():
    # İki kıyı 100 m arayla; tek köprü 400 m doğuda. Karşı kıyı kuş uçuşu 100 m, yürüyerek 900 m.
    network = _network([(0, 0), (400, 0), (800, 0)], [(0, 100), (400, 100), (800, 100)], [(400, 0), (400, 100)])
    (index, distance), = network.distances(_points((0, 0)), _points((0, 100), (200, 0)), 1000)
    assert dict(zip(index.tolist(), distance.round(6).tolist(), strict=True)) == {0: 900.0, 1: 200.0}
    (index, _), = network.distances(_points((0, 0)), _points((0, 100), (200, 0)), 300)
    assert index.tolist() == [1]


def test_lines_that_cross_without_a_shared_node_are_not_connected():
    network = _network([(0, 0), (1200, 0)], [(600, -600), (600, 600)])
    (index, _), = network.distances(_points((600, 0)), _points((800, 0), (600, 200)), 300)
    assert len(index) == 1


def test_gaps_to_the_network_count_as_walking():
    network = _network([(0, 0), (1000, 0)])
    (index, distance), = network.distances(_points((0, 30)), _points((100, 40)), 300)
    assert distance[0] == pytest.approx(170)
    assert not len(network.distances(_points((0, 30)), _points((100, 40)), 169)[0][0])


def test_short_isolated_fragments_are_dropped():
    network = _network([(0, 0), (2000, 0)], [(0, 50), (100, 50)])
    assert network.xy[:, 1].max() == 0


def test_distances_match_floyd_warshall_on_random_networks():
    rng = np.random.default_rng(3)
    nodes = rng.uniform(0, 600, (25, 2)).round(1)
    edges = [(i, j) for i in range(25) for j in range(i) if rng.random() < 0.15] + [(i, i + 1) for i in range(24)]
    exact = np.full((25, 25), np.inf)
    np.fill_diagonal(exact, 0)
    for i, j in edges:
        exact[i, j] = exact[j, i] = np.hypot(*(nodes[i] - nodes[j]))
    for k in range(25):
        exact = np.minimum(exact, exact[:, [k]] + exact[[k]])
    network = _network(*[(nodes[i], nodes[j]) for i, j in edges])
    points = _points(*nodes)
    for i, (index, distance) in enumerate(network.distances(points, points, 500)):
        found = np.full(25, np.inf)
        found[index] = distance
        expected = np.where(exact[i] <= 500, exact[i], np.inf)
        assert np.allclose(found, expected)


def test_reached_streets_stay_within_the_limit():
    shape, = _network([(0, 0), (1000, 0)]).reached_streets(_points((0, 0)), 300)
    assert shape.length == pytest.approx(300)
