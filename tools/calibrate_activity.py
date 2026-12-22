"""Talepteki gündüz faaliyeti payını İstanbul raylı istasyon yolcu sayılarıyla sınar.

    python tools/calibrate_activity.py

Durak düzeyinde otobüs biniş verisi açık değildir; istasyon düzeyinde açık
olan en yakın veri İBB'nin günlük yolcu sayılarıdır. Her istasyonun yürüme
alanındaki nüfus R ve faaliyet A hesaplanır, hafta içi geçiş sayısını

    log(geçiş) = tür sabiti + b·log((1 - a)·R + a·k·A)

ile en iyi açıklayan `a` aranır. Tür (metro, tramvay, banliyö) sabiti hattın
kapasite farkını, b < 1 komşu istasyonların yolcuyu paylaşmasını karşılar. k, `mix_demand` ile aynı ölçektir: şehirdeki
toplam faaliyeti toplam nüfusa eşitler. Belirsizlik ilçe düzeyinde yeniden
örneklemeyle, tahmin gücü dışarıda bırakılan ilçelerle ölçülür.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

import geopandas as gpd  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pyogrio  # noqa: E402
import rasterio  # noqa: E402
import requests  # noqa: E402
import shapely  # noqa: E402
from rasterio.windows import from_bounds  # noqa: E402

from core.activity import cell_activity, load_activity_places, load_non_residential, without_residents  # noqa: E402
from core.city_config import load_city_config  # noqa: E402
from core.osm_amenities import _other_tags_get  # noqa: E402
from core.paths import city_data_proc, resolve_pbf_path  # noqa: E402
from core.population_grid import _GDAL_HTTP_ENV, _gdal_path  # noqa: E402
from core.text_utils import normalize_name  # noqa: E402
from core.transit_stops import _degrees  # noqa: E402
from core.walk_network import WalkNetwork, load_walk_lines  # noqa: E402

RIDERSHIP_URL = ("https://data.ibb.gov.tr/dataset/ae3b2e4b-073a-48d0-8ef3-f28f19bcb19c/resource/"
                 "cce8e138-686a-4b8d-bac0-c2a0ab294a6e/download/"
                 "2025-yl-rayl-sistemler-istasyon-bazl-yolcu-ve-yolculuk-saylar.csv")
CRS = "EPSG:32635"
CELL_M = 100.0
SHARES = np.linspace(0, 1, 101)
# Havalimanı yolcusu ne çevrede yaşar ne de OSM'deki yerlerle ölçülür; füniküler ve
# teleferik kısa bağlantı hatlarıdır.
EXCLUDED_LINE = re.compile(r"^(?:F\d|TF\d|IETT)|HAVALIMANI$")


def _base_name(name: str) -> str:
    """'Yenikapı-2', 'Şişli 2 Kuzey' gibi giriş adlarını istasyon adına indirir."""
    return re.sub(r"\b(\d+|kuzey|guney|dogu|bati|hol|m\d+)\b|[-_.]", " ", normalize_name(name), flags=re.IGNORECASE).strip()


def load_stations(path: Path) -> gpd.GeoDataFrame:
    """İstasyon başına ortalama hafta içi geçiş; aynı yerdeki hat ve girişler birleştirilir."""
    raw = pd.read_csv(path, sep=";", dtype=str, encoding="utf-8-sig").dropna(subset=["station_name"])
    date = pd.to_datetime(pd.DataFrame({part: raw[f"transaction_{part}"].astype(int) for part in ("year", "month", "day")}))
    raw["gecis"] = pd.to_numeric(raw["passage_cnt"])
    # Bayram ve tatil günleri ortancayla sönümlenir.
    raw = raw[(date.dt.weekday < 5) & ~raw["line"].str.contains(EXCLUDED_LINE)]
    raw["gun"] = date
    raw["ad"] = raw["station_name"].map(_base_name)
    raw["boylam"], raw["enlem"] = _degrees(raw["longitude"]), _degrees(raw["latitude"])
    bad = ~raw["boylam"].between(28, 30) | ~raw["enlem"].between(40.7, 41.4) | (raw["boylam"] % 1 == 0) | (raw["enlem"] % 1 == 0)
    raw.loc[bad, ["boylam", "enlem"]] = np.nan
    place = raw.groupby("ad")[["boylam", "enlem"]].median()
    daily = raw.groupby(["ad", "gun"])["gecis"].sum().groupby("ad").median()
    town = raw.groupby("ad")["town"].agg(lambda s: s.mode().iat[0] if s.notna().any() else None)
    mode = raw["line"].str[0].map({"M": "metro", "T": "tramvay"}).where(~raw["line"].str.startswith("TCDD"), "banliyo")
    mode = raw.assign(tur=mode).groupby(["ad", "tur"])["gecis"].sum().reset_index().sort_values("gecis")
    table = place.assign(gecis=daily, ilce=town, tur=mode.drop_duplicates("ad", keep="last").set_index("ad")["tur"])
    print(f"İstasyon adı {len(table)}, koordinatı olan {table['boylam'].notna().sum()}")
    table = table.dropna(subset=["boylam", "ilce"]).reset_index()
    points = gpd.GeoDataFrame(table, geometry=gpd.points_from_xy(table["boylam"], table["enlem"]), crs="EPSG:4326").to_crs(CRS)
    # Aktarma istasyonu tek yerdir: 200 m içindekiler birleşir.
    group = points.geometry.buffer(100).union_all()
    parts = gpd.GeoSeries(list(getattr(group, "geoms", [group])), crs=CRS)
    points["yer"] = parts.sindex.nearest(points.geometry, return_all=False)[1]
    points = points.sort_values("gecis", ascending=False)
    return gpd.GeoDataFrame(points.groupby("yer").agg(ad=("ad", "first"), ilce=("ilce", "first"), gecis=("gecis", "sum"),
                                                      tur=("tur", "first"),
                                                      geometry=("geometry", lambda g: shapely.union_all(g.to_numpy()).centroid)),
                            geometry="geometry", crs=CRS).reset_index(drop=True)


def near_osm_station(stations: gpd.GeoDataFrame, pbf: Path, bounds) -> pd.Series:
    """Kaynaktaki koordinatın 300 m içinde OSM istasyonu var mı? Yanlış girilmiş koordinatlar elenir."""
    points = pyogrio.read_dataframe(pbf, layer="points", bbox=bounds, columns=["other_tags"],
                                    where="other_tags LIKE '%\"railway\"=>%'")
    kind = points["other_tags"].map(lambda t: _other_tags_get(t, "railway"))
    osm = points[kind.isin({"station", "halt", "tram_stop", "subway_entrance", "stop"})].to_crs(CRS)
    index, _ = osm.sindex.query(stations.geometry, predicate="dwithin", distance=300)
    return pd.Series(stations.index.isin(index), index=stations.index)


def build_cells(bounds, pbf: Path, url: str) -> gpd.GeoDataFrame:
    """100 m hücrelerde nüfus (HRSL) ve faaliyet. İstasyonların kendisi faaliyet sayılmaz, yoksa döngüsel olurdu."""
    with rasterio.Env(**_GDAL_HTTP_ENV), rasterio.open(_gdal_path(url)) as src:
        window = from_bounds(*bounds, src.transform).round_offsets().round_lengths()
        data = src.read(1, window=window, masked=True).filled(0)
        transform = src.window_transform(window)
    data = np.nan_to_num(data)
    row, column = np.nonzero(data > 0)
    x, y = rasterio.transform.xy(transform, row, column)
    people = gpd.GeoSeries(gpd.points_from_xy(x, y), crs="EPSG:4326").to_crs(CRS)
    places = load_activity_places(pbf, bounds)
    places = places[~places["istasyon"]].to_crs(CRS)
    centre = places.geometry.centroid
    keys = np.r_[np.c_[people.x, people.y], np.c_[centre.x, centre.y]] // CELL_M
    cell, inverse = np.unique(keys.astype(int), axis=0, return_inverse=True)
    grid = gpd.GeoDataFrame({"nufus": np.bincount(inverse.ravel()[:len(people)], weights=data[row, column], minlength=len(cell))},
                            geometry=gpd.points_from_xy(*((cell + 0.5) * CELL_M).T), crs=CRS)
    grid["nufus"] = without_residents(grid, load_non_residential(pbf, bounds))
    grid["faaliyet"] = cell_activity(grid, places, CELL_M)
    return grid


def _design(people: np.ndarray, activity: np.ndarray, modes: np.ndarray, share: float) -> np.ndarray:
    return np.c_[modes, np.log((1 - share) * people + share * activity + 1)]


def fit_share(log_rides: np.ndarray, people: np.ndarray, activity: np.ndarray, modes: np.ndarray,
              shares: np.ndarray = SHARES) -> tuple[float, np.ndarray]:
    """Hata karesi toplamı en küçük olan pay ve o paydaki katsayılar (tür sabitleri, esneklik)."""
    best = (np.inf, 0.0, np.zeros(0))
    for share in shares:
        x = _design(people, activity, modes, share)
        coefficient = np.linalg.lstsq(x, log_rides, rcond=None)[0]
        error = float(((log_rides - x @ coefficient) ** 2).sum())
        if error < best[0]:
            best = (error, float(share), coefficient)
    return best[1], best[2]


def held_out_r2(log_rides: np.ndarray, people: np.ndarray, activity: np.ndarray, modes: np.ndarray, towns: np.ndarray,
                shares: np.ndarray = SHARES) -> float:
    """Her ilçe sırayla dışarıda bırakılarak ölçülen R²; kıyas yalnızca tür ortalamasını bilen modeldir."""
    error = baseline = 0.0
    for town in np.unique(towns):
        out = towns == town
        share, coefficient = fit_share(log_rides[~out], people[~out], activity[~out], modes[~out], shares)
        error += ((log_rides[out] - _design(people, activity, modes, share)[out] @ coefficient) ** 2).sum()
        mean = np.linalg.lstsq(modes[~out], log_rides[~out], rcond=None)[0]
        baseline += ((log_rides[out] - modes[out] @ mean) ** 2).sum()
    return 1 - error / baseline


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--walks", type=float, nargs="+", default=[400, 600, 800], help="Yürüme alanı yarıçapları, m")
    args = parser.parse_args()
    folder = city_data_proc("istanbul") / "istasyon_yolcu"
    source = folder / "2025.csv"
    if not source.exists():
        folder.mkdir(parents=True, exist_ok=True)
        response = requests.get(RIDERSHIP_URL, timeout=120)
        response.raise_for_status()
        source.write_bytes(response.content)
    stations = load_stations(source)
    config, pbf = load_city_config("istanbul"), resolve_pbf_path("istanbul")
    west, south, east, north = stations.to_crs("EPSG:4326").total_bounds
    bounds = (west - 0.02, south - 0.02, east + 0.02, north + 0.02)
    known = near_osm_station(stations, pbf, bounds)
    print(f"Birleşik istasyon {len(stations)}, OSM ile doğrulanan {known.sum()}; elenen: "
          + ", ".join(stations.loc[~known, "ad"]))
    stations = stations[known].reset_index(drop=True)
    cells = build_cells(bounds, pbf, config.population_grid_url)
    scale = cells["nufus"].sum() / cells["faaliyet"].sum()
    print(f"Hücre {len(cells):,}, nüfus {cells['nufus'].sum():,.0f}, faaliyet {cells['faaliyet'].sum():,.0f}")

    lines = load_walk_lines(pbf, bounds)
    zone = gpd.GeoSeries([stations.buffer(max(args.walks) + 200).union_all()], crs=CRS).to_crs("EPSG:4326").iloc[0]
    network = WalkNetwork.from_lines(lines.iloc[np.unique(lines.sindex.query(zone, predicate="intersects"))], CRS)
    reach = network.distances(stations.geometry, cells.geometry, max(args.walks))
    log_rides, towns = np.log(stations["gecis"].to_numpy()), stations["ilce"].to_numpy()
    modes = pd.get_dummies(stations["tur"]).to_numpy(dtype=float)
    print("Tür:", stations["tur"].value_counts().to_dict())
    rng, report = np.random.default_rng(0), {}
    for walk in args.walks:
        near = [index[distance <= walk] for index, distance in reach]
        people = np.array([cells["nufus"].to_numpy()[i].sum() for i in near])
        activity = np.array([cells["faaliyet"].to_numpy()[i].sum() for i in near]) * scale
        share, coefficient = fit_share(log_rides, people, activity, modes)
        names, draws = np.unique(towns), []
        for _ in range(300):
            pick = np.concatenate([np.flatnonzero(towns == t) for t in rng.choice(names, len(names))])
            draws.append(fit_share(log_rides[pick], people[pick], activity[pick], modes[pick], SHARES[::5])[0])
        low, high = np.percentile(draws, [2.5, 97.5])
        rank = lambda v: float(pd.Series(v).rank().corr(pd.Series(log_rides).rank()))  # noqa: E731
        report[f"{walk:.0f}"] = {
            "istasyon": len(stations), "pay": round(share, 2), "aralik_95": [round(low, 2), round(high, 2)],
            "esneklik": round(float(coefficient[-1]), 2),
            "r2_disarida": {"kestirilen": round(held_out_r2(log_rides, people, activity, modes, towns), 3),
                            **{f"pay_{a}": round(held_out_r2(log_rides, people, activity, modes, towns, np.array([a])), 3)
                               for a in (0.0, 0.25, 0.5, 0.75, 1.0)}},
            "sira_korelasyonu": {"nufus": round(rank(people), 2), "faaliyet": round(rank(activity), 2),
                                 "karisim": round(rank((1 - share) * people + share * activity), 2)},
        }
        print(f"{walk:.0f} m", json.dumps(report[f"{walk:.0f}"], ensure_ascii=False))
    (folder / "sonuc.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    stations.assign(nufus=people, faaliyet=activity).drop(columns="geometry").to_csv(folder / "istasyonlar.csv", index=False)


if __name__ == "__main__":
    main()
