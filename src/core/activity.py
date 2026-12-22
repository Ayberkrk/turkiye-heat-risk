"""Gündüz faaliyeti: insanların evi dışında nerede bulunduğunun OSM'den kaba tahmini.

Durak talebi yalnızca konut nüfusuyla ölçülürse hastane, üniversite, çarşı ve
aktarma merkezleri olduğundan önemsiz görünür; oysa hafta içi öğle saatinde
durakta bekleyenlerin çoğu evinin önünde değildir. Yer türlerinin ağırlıkları
büyüklük mertebesidir; faaliyetin talepteki payı ise İstanbul raylı istasyon
yolcu sayılarıyla sınanmıştır (tools/calibrate_activity.py).
"""

from __future__ import annotations

from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio

from core.osm_amenities import _other_tags_get

LARGE, MEDIUM, SMALL = 20.0, 5.0, 1.0

AMENITY_WEIGHTS = {
    **dict.fromkeys(("hospital", "university", "bus_station", "ferry_terminal"), LARGE),
    **dict.fromkeys(("school", "college", "clinic", "marketplace", "townhall", "courthouse", "public_building",
                     "library", "theatre", "cinema", "community_centre", "social_facility"), MEDIUM),
    **dict.fromkeys(("kindergarten", "doctors", "dentist", "pharmacy", "bank", "post_office", "restaurant", "cafe",
                     "fast_food", "bar", "pub", "place_of_worship", "police", "driving_school",
                     "language_school", "training", "veterinary"), SMALL),
}
SHOP_WEIGHTS = {"mall": LARGE, "department_store": MEDIUM, "supermarket": MEDIUM}
OFFICE_WEIGHTS = {"government": MEDIUM}
RAILWAY_WEIGHTS = {"station": LARGE, "halt": MEDIUM}
CLOSED_SHOPS = {"vacant", "no", "disused"}

NON_RESIDENTIAL_LANDUSE = {"industrial", "port", "military", "quarry", "landfill", "railway"}


def activity_weight(amenity: str | None, shop: str | None, office: str | None, railway: str | None) -> float:
    """Yerin göreli çekim ağırlığı; birden çok etikette en büyüğü geçerlidir."""
    weights = [0.0]
    if isinstance(amenity, str):
        weights.append(AMENITY_WEIGHTS.get(amenity, 0.0))
    if isinstance(shop, str) and shop not in CLOSED_SHOPS:
        weights.append(SHOP_WEIGHTS.get(shop, SMALL))
    if isinstance(office, str):
        weights.append(OFFICE_WEIGHTS.get(office, SMALL))
    if isinstance(railway, str):
        weights.append(RAILWAY_WEIGHTS.get(railway, 0.0))
    return max(weights)


def load_activity_places(pbf_path: Path, bounds: tuple[float, float, float, float]) -> gpd.GeoDataFrame:
    """`bounds` (EPSG:4326) içindeki çekim noktaları: `agirlik`, `istasyon` (raylı) ve geometri (nokta ya da alan)."""
    tags = ("amenity", "shop", "office", "railway")
    points = pyogrio.read_dataframe(
        pbf_path, layer="points", bbox=tuple(bounds), columns=["other_tags"],
        where=" OR ".join(f"other_tags LIKE '%\"{t}\"=>%'" for t in tags))
    for tag in tags:
        points[tag] = [_other_tags_get(t, tag) for t in points["other_tags"]]
    areas = pyogrio.read_dataframe(
        pbf_path, layer="multipolygons", bbox=tuple(bounds), columns=["amenity", "shop", "office", "other_tags"],
        where="amenity IS NOT NULL OR shop IS NOT NULL OR office IS NOT NULL OR other_tags LIKE '%\"railway\"=>%'")
    areas["railway"] = [_other_tags_get(t, "railway") for t in areas["other_tags"]]
    places = pd.concat([points[[*tags, "geometry"]], areas[[*tags, "geometry"]]], ignore_index=True)
    places["agirlik"] = [activity_weight(*row) for row in places[list(tags)].itertuples(index=False)]
    places["istasyon"] = places["railway"].isin(RAILWAY_WEIGHTS)
    places = places.loc[places["agirlik"] > 0, ["agirlik", "istasyon", "geometry"]]
    return gpd.GeoDataFrame(places.reset_index(drop=True), geometry="geometry", crs=points.crs)


def cell_activity(grid: gpd.GeoDataFrame, places: gpd.GeoDataFrame, size: float) -> np.ndarray:
    """Hücre başına faaliyet ağırlığı.

    Kampüs gibi büyük alanların ağırlığı kapladıkları hücrelere eşit bölünür;
    tek merkez noktası, kampüsün kapısındaki durağı kampüsten koparırdı.
    Bir hücre en çok bir büyük çekim noktası kadar sayılır: İzmir'de tek bir
    iş merkezinin her firması ayrı girildiği için 1 hektar, bütün şehrin
    faaliyetinin %4'ünü taşıyordu. Bu talep değil, çizim ayrıntısıdır.
    """
    total = np.zeros(len(grid))
    places = places.to_crs(grid.crs).reset_index(drop=True)
    row = pd.Series(np.arange(len(grid)), index=pd.MultiIndex.from_arrays([
        np.floor(grid.geometry.x / size).astype(int), np.floor(grid.geometry.y / size).astype(int)]))
    place, cell = grid.sindex.query(places.geometry, predicate="contains")
    share = np.bincount(place, minlength=len(places))
    weight = places["agirlik"].to_numpy()
    np.add.at(total, cell, weight[place] / share[place])

    small = places[share == 0]
    centre = small.geometry.centroid
    keys = pd.MultiIndex.from_arrays([np.floor(centre.x / size).astype(int), np.floor(centre.y / size).astype(int)])
    at = row.index.get_indexer(keys)
    np.add.at(total, at[at >= 0], small["agirlik"].to_numpy()[at >= 0])
    return np.minimum(total, LARGE)


def load_non_residential(pbf_path: Path, bounds: tuple[float, float, float, float]) -> gpd.GeoDataFrame:
    """Kimsenin oturmadığı kabul edilen alanlar (sanayi, liman, askeri alan, ocak)."""
    kinds = ", ".join(f"'{kind}'" for kind in sorted(NON_RESIDENTIAL_LANDUSE))
    areas = pyogrio.read_dataframe(pbf_path, layer="multipolygons", bbox=tuple(bounds), columns=["landuse"],
                                   where=f"landuse IN ({kinds})", on_invalid="ignore")
    return areas.loc[areas.geometry.notna(), ["geometry"]].reset_index(drop=True)


def without_residents(cells: gpd.GeoDataFrame, areas: gpd.GeoDataFrame | None) -> np.ndarray:
    """Hücre nüfusu; merkezi `areas` içinde kalan hücrede 0.

    Nüfus ızgarası sayımı uydudan görülen binalara dağıtır ve fabrikayı konuttan
    ayırmaz: Gaziantep'te nüfusun %12'si sanayi alanlarına düşüyordu.
    """
    people = cells["nufus"].to_numpy(dtype=float, copy=True)
    if areas is not None and len(areas):
        people[np.unique(cells.sindex.query(areas.to_crs(cells.crs).geometry, predicate="contains")[1])] = 0.0
    return people
