import itertools
import json
import zipfile

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, Point

import stop_heat
from core import transit_stops as ts
from core.city_config import CityConfig

CRS = "EPSG:32635"


def _write_gtfs(path, stop_times, trips, stops=None, prefix="GtfsFiles/", route_types=None):
    stops = stops or [("A", 38.4, 27.1), ("B", 38.41, 27.1), ("C", 38.42, 27.1)]
    routes = sorted({r for _, r, _ in trips})
    tables = {
        "stops.txt": "stop_id,stop_name,stop_lat,stop_lon\n" + "".join(f"{i},Durak {i},{y},{x}\n" for i, y, x in stops),
        "calendar.txt": "service_id,monday,wednesday\nHI,1,1\nPZ,0,0\n",
        "routes.txt": "route_id,route_type\n" + "".join(f"{r},{(route_types or {}).get(r, 3)}\n" for r in routes),
        "trips.txt": "route_id,service_id,trip_id\n" + "".join(f"{r},{s},{t}\n" for t, r, s in trips),
        "stop_times.txt": "trip_id,departure_time,stop_id,stop_sequence\n"
                          + "".join(f"{t},{d},{s},{n}\n" for t, d, s, n in stop_times),
    }
    with zipfile.ZipFile(path, "w") as archive:
        for name, text in tables.items():
            archive.writestr(prefix + name, "﻿" + text)
    return path


def _trip(trip_id, hour, minute=0):
    return [(trip_id, f"{hour:02d}:{minute:02d}:00", "A", 9), (trip_id, f"{hour:02d}:{minute + 5:02d}:00", "B", 10)]


def test_service_counts_only_weekday_midday_boardings(tmp_path):
    times = (_trip("t1", 11) + _trip("t2", 16) + _trip("sabah", 8) + _trip("sinir", 17) + _trip("gece", 25)
             + _trip("pazar", 12) + _trip("metro", 12))
    trips = [(t, "1", "HI") for t in ("t1", "t2", "sabah", "sinir", "gece")] + [("pazar", "1", "PZ"), ("metro", "M", "HI")]
    path = _write_gtfs(tmp_path / "g.zip", times, trips, route_types={"M": 1})
    service = ts.stop_service(path).set_index("durak_id")
    assert service.loc["A", "sefer_sayisi"] == 2
    # B seferlerin son durağıdır (sıra 10 > 9; metin olarak karşılaştırılsaydı tersi çıkardı).
    assert service.loc["B", "sefer_sayisi"] == 0
    assert pd.isna(service.loc["C", "bekleme_dk"])


def test_wait_is_trip_weighted_half_headway_with_cap(tmp_path):
    frequent = [x for k in range(36) for x in _trip(f"s{k}", 11 + k // 6, (k % 6) * 9)]  # 10 dk'da bir
    rare = _trip("r0", 12)  # tek sefer: 180 dk değil 15 dk
    trips = [(f"s{k}", "1", "HI") for k in range(36)] + [("r0", "2", "HI")]
    service = ts.stop_service(_write_gtfs(tmp_path / "g.zip", frequent + rare, trips)).set_index("durak_id")
    assert service.loc["A", "hat_sayisi"] == 2
    assert service.loc["A", "bekleme_dk"] == pytest.approx((36 * 5 + 1 * 15) / 37)


def test_same_departure_listed_twice_counts_once(tmp_path):
    trips = [("t1", "1", "HI"), ("t2", "1", "HI")]
    service = ts.stop_service(_write_gtfs(tmp_path / "g.zip", _trip("t1", 12) + _trip("t2", 12), trips))
    assert service.set_index("durak_id").loc["A", "sefer_sayisi"] == 1


def test_iett_format_blank_times_variants_and_broken_coordinates(tmp_path):
    """Noktalı virgül, .csv, boş ara saatler, hat başına birden çok route_id, bozuk ondalık ayırıcı."""
    tables = {
        "stops": ["stop_id;stop_name;stop_lat;stop_lon", "A;A;410.191.700.005.564;286.843.529.999.755",
                  "B;B;41.02;28.69", "C;C;41.03;28.70"],
        "calendar": ["service_id;wednesday", "0;1"],
        "routes": ["route_id;route_short_name;route_type", "10;34;3", "11;34;3"],
        "trips": ["trip_id;route_id;service_id", "x;10;0", "y;11;0"],
        # B'nin saati iki uç arasından: x için 10:55-11:15 -> 11:05 (pencere içinde), A pencere dışında.
        "stop_times": ["trip_id;stop_id;stop_sequence;departure_time", "x;A;1;10:55:00", "x;B;2;", "x;C;3;11:15:00",
                       "y;A;1;12:00:00", "y;B;2;", "y;C;3;12:20:00"],
    }
    with zipfile.ZipFile(tmp_path / "g.zip", "w") as archive:
        for name, rows in tables.items():
            archive.writestr(f"{name}.csv", "\ufeff" + "\n".join(rows))
    service = ts.stop_service(tmp_path / "g.zip").set_index("durak_id")
    assert service.loc["A", ["enlem", "boylam"]].tolist() == pytest.approx([41.0191700005564, 28.6843529999755])
    assert service["sefer_sayisi"].to_dict() == {"A": 1, "B": 2, "C": 0}
    assert service.loc["B", "hat_sayisi"] == 1


def test_only_buses_count(tmp_path):
    trips = [("t", "T", "HI"), ("b", "B", "HI")]
    path = _write_gtfs(tmp_path / "g.zip", _trip("t", 12) + _trip("b", 13), trips, route_types={"T": 0})
    assert ts.stop_service(path).set_index("durak_id").loc["A", "sefer_sayisi"] == 1
    # Tramvay beslemesinde (Eskişehir) yalnızca tramvay kalır.
    tram = ts.stop_service(_write_gtfs(tmp_path / "t.zip", _trip("t", 12) + _trip("b", 13) + _trip("b2", 14),
                                       [*trips, ("b2", "B", "HI")], route_types={"T": 0}), route_type=ts.TRAM_ROUTE_TYPE)
    assert tram.set_index("durak_id").loc["A", "sefer_sayisi"] == 1


def test_degrees_repairs_both_broken_separator_forms():
    values = pd.Series(["41.0191", "410.191.700.005.564", "409.385", "294.095", None])
    assert ts._degrees(values)[:4].tolist() == pytest.approx([41.0191, 41.0191700005564, 40.9385, 29.4095])
    assert np.isnan(ts._degrees(values)[4])


def test_network_distance_changes_the_choice():
    # Durak 0 kalabalığın 50 m karşısında ama arada dere var; durak 1 aynı kıyıda 200 m ötede.
    lines = gpd.GeoDataFrame(geometry=[LineString([(0, 0), (2000, 0)]), LineString([(0, 50), (2000, 50)]),
                                       LineString([(2000, 0), (2000, 50)])], crs=CRS)
    stops = _stops([(0, 0), (200, 50)], [90, 60])
    cells = gpd.GeoDataFrame({"nufus": [100.0]}, geometry=[Point(0, 50)], crs=CRS)
    assert ts.select_shelters(stops, cells, 1)[0]["durak_id"].item() == "0"
    network = ts.WalkNetwork.from_lines(lines, CRS)
    assert ts.select_shelters(stops, cells, 1, network=network)[0]["durak_id"].item() == "1"


def test_default_count_is_a_tenth_of_candidates_up_to_fifty():
    assert [stop_heat.default_count(n) for n in (4, 111, 4000)] == [1, 11, 50]


def test_gtfs_without_weekday_surface_service_is_an_error(tmp_path):
    with pytest.raises(ValueError, match="hafta içi"):
        ts.stop_service(_write_gtfs(tmp_path / "g.zip", _trip("p", 12), [("p", "1", "PZ")]))


def test_risk_rises_with_heat_and_wait_and_honours_weight():
    hvi, wait = pd.Series([20.0, 80.0, 80.0]), pd.Series([5.0, 5.0, 15.0])
    assert ts.stop_risk(hvi, wait).is_monotonic_increasing
    only_heat = ts.stop_risk(hvi, wait, ts.StopSettings(wait_weight=0))
    assert only_heat[1] == pytest.approx(only_heat[2])
    assert ts.stop_risk(pd.Series([100.0]), pd.Series([15.0]))[0] == pytest.approx(100)


def _stops(points, risk, trips=None):
    return gpd.GeoDataFrame({
        "durak_id": [str(i) for i in range(len(points))], "durak_riski": risk,
        "sefer_sayisi": trips or [20] * len(points)}, geometry=[Point(p) for p in points], crs=CRS)


def test_selection_spreads_instead_of_stacking_neighbours():
    stops = _stops([(0, 0), (20, 0), (2000, 0)], [90, 89, 60])
    cells = gpd.GeoDataFrame({"nufus": [100.0, 100.0]}, geometry=[Point(0, 50), Point(2000, 50)], crs=CRS)
    chosen, summary = ts.select_shelters(stops, cells, 2)
    assert chosen["durak_id"].tolist() == ["0", "2"]
    assert summary["kapsanan_nufus"] == 200
    assert summary["karsilastirma"]["en_riskli_duraklar"]["nufus"] == 100
    assert chosen["yeni_kapsanan_nufus"].tolist() == [100, 100]


def test_rarely_served_stops_are_not_candidates():
    stops = _stops([(0, 0), (20, 0)], [95, 60], trips=[4, 30])
    cells = gpd.GeoDataFrame({"nufus": [100.0]}, geometry=[Point(0, 50)], crs=CRS)
    chosen, _ = ts.select_shelters(stops, cells, 1)
    assert chosen["durak_id"].tolist() == ["1"]
    with pytest.raises(ValueError, match="Gölgelik sayısı"):
        ts.select_shelters(stops, cells, 2)


@pytest.mark.parametrize("seed", range(6))
def test_greedy_and_bound_bracket_the_true_optimum(seed):
    rng = np.random.default_rng(seed)
    stops = _stops(rng.uniform(0, 1500, (12, 2)), rng.uniform(20, 100, 12))
    cells = gpd.GeoDataFrame({"nufus": rng.uniform(1, 200, 80)},
                             geometry=[Point(p) for p in rng.uniform(0, 1500, (80, 2))], crs=CRS)
    risk, people = stops["durak_riski"].to_numpy() / 100, cells["nufus"].to_numpy()
    covered = ts._coverage(stops, cells, 300)
    value = lambda s: float(people @ ts._benefit(list(s), covered, risk, people))  # noqa: E731
    optimum = max(value(s) for s in itertools.combinations(range(12), 4))
    chosen, summary = ts.select_shelters(stops, cells, 4)
    greedy = value([int(i) for i in chosen["durak_id"]])
    assert greedy >= (1 - 1 / np.e) * optimum - 1e-6
    # Bildirilen oran gerçek oranı asla aşmamalı.
    assert summary["en_iyiye_gore_en_az_oran"] <= greedy / optimum + 1e-3


def test_coverage_matches_brute_force_including_stops_without_cells():
    stops = _stops([(0, 0), (9000, 9000), (250, 0)], [1, 1, 1])
    cells = gpd.GeoDataFrame({"nufus": [1.0] * 3}, geometry=[Point(0, 0), Point(300, 0), Point(540, 0)], crs=CRS)
    assert [sorted(c) for c in ts._coverage(stops, cells, 300)] == [[0, 1], [], [0, 1, 2]]


def _roads():
    y = np.arange(0, 2000, 100)
    lines = [LineString([(500000, 4250000 + v), (501000, 4250000 + v)]) for v in y]
    return gpd.GeoDataFrame({
        "hvi_percentage_2026": np.linspace(10, 90, len(y)), "lst_mean_2026": 40.0, "ndvi_mean_2026": 0.2,
        "mahalle_adi": "M", "ilce_adi": "I", "nufus_yogunlugu": 10000.0}, geometry=lines, crs=CRS).to_crs("EPSG:4326")


def _stop_table(points):
    wgs = gpd.GeoSeries([Point(p) for p in points], crs=CRS).to_crs("EPSG:4326")
    return pd.DataFrame({"durak_id": [str(i) for i in range(len(points))], "durak_adi": "D", "enlem": wgs.y,
                         "boylam": wgs.x, "sefer_sayisi": 20, "hat_sayisi": 1, "bekleme_dk": 9.0})


def test_stops_outside_the_scored_area_are_dropped_and_ties_take_the_riskier_road():
    scored = ts.score_stops(_stop_table([(500500, 4250000), (500500, 4250050), (500500, 4260000)]), _roads(), "2026", CRS)
    assert sorted(scored["durak_id"]) == ["0", "1"]
    hvi = scored.set_index("durak_id")["hvi"]
    assert hvi["0"] == pytest.approx(10)
    assert hvi["1"] == pytest.approx(10 + 80 / 19, rel=1e-3)


def test_demand_cells_do_not_double_count_overlapping_roads():
    stops = ts.score_stops(_stop_table([(500500, 4251000)]), _roads(), "2026", CRS)
    cells = ts.demand_cells(_roads(), stops)
    # 7x7 hücre, 10.000 kişi/km² x 0,01 km² = hücre başına 100 kişi.
    assert len(cells) == 49
    assert cells["nufus"].sum() == pytest.approx(4900)


def _write_osm(path):
    """OGR'nin okuduğu küçük OSM dosyası: 100 m aralıklı doğu-batı sokakları, iki dik sokak, bir hastane."""
    xs, ys = range(500000, 501001, 250), range(4250000, 4252000, 100)
    wgs = gpd.GeoSeries([Point(x, y) for y in ys for x in xs], crs=CRS).to_crs("EPSG:4326")
    node = lambda row, column: row * len(xs) + column + 1  # noqa: E731
    text = [f'<node id="{i + 1}" version="1" lat="{p.y:.7f}" lon="{p.x:.7f}">'
            + ('<tag k="amenity" v="hospital"/>' if i == 7 else "") + "</node>" for i, p in enumerate(wgs)]
    ways = [[node(r, c) for c in range(len(xs))] for r in range(len(ys))]
    ways += [[node(r, c) for r in range(len(ys))] for c in (0, 2)]
    for k, refs in enumerate(ways):
        text.append(f'<way id="{k + 1}" version="1">' + "".join(f'<nd ref="{r}"/>' for r in refs)
                    + '<tag k="highway" v="residential"/></way>')
    path.write_text('<?xml version="1.0"?><osm version="0.6">' + "".join(text) + "</osm>", encoding="utf-8")
    return path


def test_command_writes_all_outputs(monkeypatch, tmp_path):
    proc = tmp_path / "proc"
    proc.mkdir()
    _roads().to_file(proc / "roads_with_hvi.geojson", driver="GeoJSON")
    config = CityConfig(city_id="test", name="Test", bbox=[26, 38, 28, 39], crs=CRS, max_cloud_cover=30, osm_pbf_url="",
                        drive_highway_types=["residential"], admin_level_ilce="6", admin_level_mahalle="8",
                        population_adapter_path="unused")
    monkeypatch.setattr("stop_heat.city_data_proc", lambda city_id: proc)
    monkeypatch.setattr("stop_heat.load_city_config", lambda city_id: config)
    monkeypatch.setattr("stop_heat.resolve_pbf_path", lambda city_id: _write_osm(tmp_path / "sokaklar.osm"))
    table = _stop_table([(500500, 4250000 + 400 * k) for k in range(4)])
    points = [(f"S{k}", r.enlem, r.boylam) for k, r in enumerate(table.itertuples())] + [("SON", 38.0, 26.0)]
    times = [(f"t{i}", f"{11 + i // 4}:{(i % 4) * 15:02d}:00", s, n)
             for i in range(24) for n, (s, _, _) in enumerate(points)]
    gtfs = _write_gtfs(tmp_path / "g.zip", times, [(f"t{i}", "1", "HI") for i in range(24)], points, prefix="")

    stop_heat.run("test", 2, gtfs, out_dir=tmp_path / "out")

    chosen = pd.read_csv(tmp_path / "out" / "golgelik_onerisi.csv")
    assert chosen["oncelik"].tolist() == [1, 2]
    located = table.assign(durak_id=[p[0] for p in points[:4]]).set_index("durak_id").loc[chosen["durak_id"]]
    assert np.allclose(chosen["enlem"], located["enlem"], atol=1e-5)
    summary = json.loads((tmp_path / "out" / "ozet.json").read_text(encoding="utf-8"))
    assert summary["puanlanan_durak"] == 4 and summary["sinirlamalar"]
    assert set(summary["ayni_kalan_secim"]) >= {"yurume_200_m", "kus_ucusu_mesafe", "faaliyet_payi_0.0"}
    assert 0 < summary["kapsanan_talep_payi"] <= 1
    assert "hangi durağa gölgelik" in (tmp_path / "out" / "index.html").read_text(encoding="utf-8")
