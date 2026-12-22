import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import Point, box

from core import activity
from core import transit_stops as ts

CRS = "EPSG:32635"


def _grid(n=4, size=100):
    return gpd.GeoDataFrame(geometry=[Point((i + 0.5) * size, (j + 0.5) * size) for i in range(n) for j in range(n)], crs=CRS)


def test_weight_takes_the_strongest_tag_and_ignores_empty_shops():
    assert activity.activity_weight("hospital", None, None, None) == activity.LARGE
    assert activity.activity_weight("cafe", "mall", None, None) == activity.LARGE
    assert activity.activity_weight(None, "bakery", None, None) == activity.SMALL
    assert activity.activity_weight("parking", "vacant", None, None) == 0


def test_campus_weight_is_spread_and_total_is_preserved():
    places = gpd.GeoDataFrame({"agirlik": [20.0, 3.0]}, geometry=[box(0, 0, 200, 200), Point(310, 310)], crs=CRS)
    result = activity.cell_activity(_grid(), places, 100)
    assert np.sort(result)[-5:].tolist() == [3, 5, 5, 5, 5]
    assert result.sum() == pytest.approx(23)


def test_a_densely_mapped_cell_counts_as_one_large_place():
    places = gpd.GeoDataFrame({"agirlik": [1.0] * 500}, geometry=[Point(50, 50)] * 500, crs=CRS)
    assert activity.cell_activity(_grid(), places, 100).max() == activity.LARGE


def test_places_outside_the_grid_are_ignored():
    places = gpd.GeoDataFrame({"agirlik": [5.0]}, geometry=[Point(9000, 9000)], crs=CRS)
    assert activity.cell_activity(_grid(), places, 100).sum() == 0


def test_demand_mix_keeps_the_population_total():
    cells = gpd.GeoDataFrame({"nufus": [100.0, 0.0], "faaliyet": [0.0, 7.0]}, geometry=[Point(0, 0), Point(1, 1)], crs=CRS)
    assert ts.mix_demand(cells, 0.0).tolist() == [100, 0]
    assert ts.mix_demand(cells, 0.5).tolist() == [50, 50]
    assert ts.mix_demand(cells.assign(faaliyet=0.0), 0.5).tolist() == [100, 0]


def test_shelter_follows_activity_where_nobody_lives():
    stops = gpd.GeoDataFrame({"durak_id": ["ev", "hastane"], "durak_riski": [70.0, 70.0], "sefer_sayisi": 20},
                             geometry=[Point(0, 0), Point(5000, 0)], crs=CRS)
    cells = gpd.GeoDataFrame({"nufus": [100.0, 0.0], "faaliyet": [0.0, 20.0]}, geometry=[Point(0, 0), Point(5000, 0)], crs=CRS)
    pick = lambda share: ts.select_shelters(stops, cells.assign(talep=ts.mix_demand(cells, share)), 1)[0]["durak_id"].item()  # noqa: E731
    assert pick(0.2) == "ev"
    assert pick(0.8) == "hastane"
