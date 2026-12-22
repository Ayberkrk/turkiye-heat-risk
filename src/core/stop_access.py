"""Sıcakta durağa yürüme: nüfusun sık seferli toplu taşımaya yol ağı uzaklığı.

Gölgelik seçimi (core/transit_stops.py) var olan durağı iyileştirir; bu modül
durağın uzak kaldığı yeri gösterir. Her 100 m hücre için sık seferli en yakın
durağa yürüme mesafesi ölçülür ve hücrenin yüzey sıcaklığıyla birlikte okunur.

HVI'den farklı olarak sonuçlar metre ve °C cinsindendir, şehir içinde
ölçeklenmez. Şehirler arası kıyasta yine de analiz alanlarının ve tarifelerin
kapsamı farklıdır (dolmuş ve minibüs hiçbir tarifede yoktur).
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely

from core.activity import without_residents
from core.osm_amenities import _other_tags_get
from core.walk_network import WalkNetwork

# Otobüs durağı için yaygın planlama eşiği; 300 ve 500 m sonuçları da özete yazılır.
FAR_M = 400.0
THRESHOLDS_M = (300, 400, 500)
# Bundan uzaktaki hücrenin mesafesi ölçülmez, "daha uzak" sayılır.
LIMIT_M = 2000.0
URBAN_RAIL = {"subway", "light_rail", "monorail"}
# OSM'de İZBAN ve Marmaray durakları şehirler arası garlarla aynı etiketi taşır.
# Yalnızca banliyö hattı sık çalışan şehirlerde düz `station` sık seferli sayılır.
SUBURBAN_RAIL_CITIES = {"izmir", "istanbul"}


def load_rail_stops(pbf_path: Path, bounds: tuple[float, float, float, float], suburban: bool) -> gpd.GeoDataFrame:
    """Metro ve tramvay durakları. Açık tarifelerin çoğunda raylı sistem eksik olduğu için OSM'den okunur."""
    points = pyogrio.read_dataframe(pbf_path, layer="points", bbox=tuple(bounds), columns=["other_tags"],
                                    where="other_tags LIKE '%\"railway\"=>%'")
    kind = points["other_tags"].map(lambda tags: _other_tags_get(tags, "railway"))
    station = points["other_tags"].map(lambda tags: _other_tags_get(tags, "station"))
    keep = (kind == "tram_stop") | (kind.isin({"station", "halt"}) & station.isin(URBAN_RAIL))
    if suburban:
        keep |= kind.isin({"station", "halt"}) & station.isna()
    return points.loc[keep, ["geometry"]].reset_index(drop=True)


def population_cells(roads: gpd.GeoDataFrame, year: str, size: float,
                     non_residential: gpd.GeoDataFrame | None = None) -> gpd.GeoDataFrame:
    """Analiz alanının tamamındaki nüfuslu hücreler: `nufus`, `lst`, mahalle ve ilçe.

    Hücre değerlerini en yakın yoldan alır (`demand_cells` ile aynı kural);
    `size` içinde yolu olmayan hücre boş sayılır. `roads` metre birimli CRS'tedir.
    """
    lst = f"lst_mean_{year}"
    known = roads.loc[roads["nufus_yogunlugu"].notna() & roads[lst].notna(),
                      ["nufus_yogunlugu", lst, "mahalle_adi", "ilce_adi", "geometry"]]
    points = shapely.get_coordinates(shapely.segmentize(known.geometry.to_numpy(), size))
    base = np.unique(np.floor(points / size).astype(int), axis=0)
    offsets = np.array([(i, j) for i in (-1, 0, 1) for j in (-1, 0, 1)])
    cells = np.unique((base[:, None, :] + offsets[None, :, :]).reshape(-1, 2), axis=0)
    centres = (cells + 0.5) * size
    grid = gpd.GeoDataFrame(geometry=gpd.points_from_xy(centres[:, 0], centres[:, 1]), crs=roads.crs)
    near = gpd.sjoin_nearest(grid, known, how="inner", max_distance=size).groupby(level=0)
    grid["nufus"] = near["nufus_yogunlugu"].mean() * (size / 1000) ** 2
    grid["nufus"] = without_residents(grid.fillna({"nufus": 0.0}), non_residential)
    grid["lst"] = near[lst].mean()
    grid[["mahalle_adi", "ilce_adi"]] = near[["mahalle_adi", "ilce_adi"]].first()
    return grid[grid["nufus"] > 0].reset_index(drop=True)


def weighted_median(values: np.ndarray, weights: np.ndarray) -> float:
    order = np.argsort(values, kind="stable")
    total = np.cumsum(weights[order])
    return float(values[order][np.searchsorted(total, total[-1] / 2)])


def measure_access(cells: gpd.GeoDataFrame, frequent: gpd.GeoSeries, any_service: gpd.GeoSeries,
                   network: WalkNetwork) -> tuple[gpd.GeoDataFrame, dict]:
    """Hücrelere yürüme mesafesi ekler ve şehir özetini döndürür.

    `sicak`: hücre, nüfusun ortancasından daha sıcak yerde. Nüfusun yarısı
    tanım gereği sıcaktadır; uzakta oturanlarda bu payın %50'yi aşması,
    durağa uzun yürüyenlerin daha sıcak yerde yaşadığını gösterir.
    """
    cells = cells.copy()
    cells["yurume_m"] = network.nearest(frequent, cells.geometry, LIMIT_M)
    people, walk, heat = cells["nufus"].to_numpy(), cells["yurume_m"].to_numpy(), cells["lst"].to_numpy()
    any_walk = network.nearest(any_service, cells.geometry, LIMIT_M)
    middle = weighted_median(heat, people)
    far = walk > FAR_M
    cells["uzak"], cells["sicak"] = far, heat > middle
    total = people.sum()
    share = lambda mask: round(float(people[mask].sum() / total), 4)  # noqa: E731
    mean = lambda mask: float(np.average(heat[mask], weights=people[mask])) if people[mask].sum() else None  # noqa: E731
    far_heat, near_heat = mean(far), mean(~far)
    median_walk = weighted_median(walk, people)
    return cells, {
        "nufus": int(round(total)),
        "sik_durak": len(frequent),
        "ortanca_yurume_m": round(median_walk) if np.isfinite(median_walk) else None,
        "uzak_nufus_payi": {str(limit): share(walk > limit) for limit in THRESHOLDS_M},
        "her_durak_uzak_nufus_payi": share(any_walk > FAR_M),
        "uzak_ve_sicak_nufus_payi": share(far & cells["sicak"].to_numpy()),
        "uzak_ve_sicak_nufus": int(round(people[far & cells["sicak"].to_numpy()].sum())),
        "uzaktakilerin_sicaktaki_payi": round(float(people[far & cells["sicak"].to_numpy()].sum() / people[far].sum()), 3)
        if people[far].sum() else None,
        "lst_farki_uzak_yakin": round(far_heat - near_heat, 2) if far_heat is not None and near_heat is not None else None,
        "ortanca_lst": round(middle, 1),
    }


def neighbourhood_table(cells: gpd.GeoDataFrame) -> pd.DataFrame:
    """Mahalle başına uzak ve sıcak yerde yaşayan nüfus; en çok etkilenen önce."""
    people = cells["nufus"]
    table = pd.DataFrame({
        "ilce_adi": cells["ilce_adi"], "mahalle_adi": cells["mahalle_adi"], "nufus": people,
        "uzak_nufus": people.where(cells["uzak"], 0.0), "uzak_ve_sicak_nufus": people.where(cells["uzak"] & cells["sicak"], 0.0),
        "lst_ort": people * cells["lst"],
    }).groupby(["ilce_adi", "mahalle_adi"], as_index=False).sum()
    table["lst_ort"] = (table["lst_ort"] / table["nufus"]).round(1)
    table.insert(4, "uzak_nufus_payi", (table["uzak_nufus"] / table["nufus"]).round(3))
    counts = ["nufus", "uzak_nufus", "uzak_ve_sicak_nufus"]
    table[counts] = table[counts].round().astype(int)
    return table.sort_values(["uzak_ve_sicak_nufus", "ilce_adi", "mahalle_adi"], ascending=[False, True, True],
                             ignore_index=True)


def cell_area(cells: gpd.GeoDataFrame, size: float) -> shapely.Geometry:
    """Hücrelerin birleşik alanı (harita katmanı için)."""
    x, y, half = cells.geometry.x.to_numpy(), cells.geometry.y.to_numpy(), size / 2
    return shapely.union_all(shapely.box(x - half, y - half, x + half, y + half))
