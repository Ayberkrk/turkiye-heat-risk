"""Toplu taşıma duraklarının ısı riski ve gölgelik yer seçimi.

HVI yol segmentlerini puanlar; oysa sıcağa uzun süre maruz kalan, durakta
bekleyen yolcudur. Bu modül bir GTFS tarifesini mevcut HVI çıktısıyla
birleştirip iki soruyu yanıtlar:

1. Hangi durakta beklemek en riskli? `durak_riski`, durağın bulunduğu yolun
   HVI'si ile öğle saatlerindeki ortalama beklemenin geometrik ortalamasıdır.
2. K gölgelik nereye konmalı? Her kişi, yürüme mesafesindeki gölgelikli
   durakların en risklisi kadar fayda sağlar; toplam fayda en büyüklenir
   (ağırlıklı maksimum kapsama). En riskli K durağı seçmek, birbirine komşu
   duraklara yığılıp aynı insanları tekrar tekrar kapsardı.

Durak düzeyinde biniş sayısı açık veri değildir. Talep, durağın çevresinde
YAŞAYAN nüfustur; aktarma merkezleri ve iş bölgeleri bu yüzden olduğundan
düşük görünür. Sefer sayısı talep yerine konmaz: bekleme sefer sayısıyla ters
orantılı olduğundan ikisinin çarpımı yalnızca durağın hat sayısını verirdi.
"""

from __future__ import annotations

import heapq
import io
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import geopandas as gpd
import numpy as np
import pandas as pd

from core.hvi import COMPONENT_FLOOR

# GTFS route_type 1 metrodur; istasyonlar çoğunlukla yer altında ya da kapalıdır.
EXCLUDED_ROUTE_TYPES = {"1"}

# Resmi GTFS tarifeleri: şehir kimliği -> (adres, atıf). Şehir config.yaml'ına
# konmaz: config HVI önbelleğinin parmak izine girer ve HVI'yi etkilemeyen bir
# adres değişikliği tüm endeksi yeniden hesaplatırdı.
GTFS_FEEDS = {
    "izmir": ("https://www.eshot.gov.tr/gtfs/bus-eshot-gtfs.zip",
              "Tarife: ESHOT GTFS, İzmir Büyükşehir Belediyesi Açık Veri Portalı."),
}


@dataclass(frozen=True)
class StopSettings:
    # Yüzey sıcaklığının en yüksek olduğu saatler (yarı açık aralık).
    start_hour: int = 11
    end_hour: int = 17
    # Seyrek hatta yolcu tarifeye bakıp gelir; beklemesi sefer aralığıyla sınırsız büyümez.
    max_wait_min: float = 15.0
    wait_weight: float = 0.5
    # Bu uzaklıkta puanlı yol yoksa durak analiz alanının dışındadır.
    max_road_distance_m: float = 100.0
    walk_m: float = 300.0
    cell_m: float = 100.0
    # Gölgelik adayı olmak için pencerede en az bu kadar sefer (varsayılan: saatte iki).
    # Günde birkaç otobüs geçen durakta bekleyen az olur, çevredekiler başka durağı kullanır.
    min_trips: int = 12


def _read_table(archive: zipfile.ZipFile, name: str, columns: list[str]) -> pd.DataFrame:
    """Tabloyu arşivin neresinde olursa olsun okur; bazı yayıncılar dosyaları alt klasöre koyar."""
    matches = [n for n in archive.namelist() if PurePosixPath(n).name == name]
    if len(matches) != 1:
        raise ValueError(f"GTFS arşivinde tek bir {name} bekleniyordu, {len(matches)} bulundu.")
    with archive.open(matches[0]) as raw:
        return pd.read_csv(io.TextIOWrapper(raw, encoding="utf-8-sig"), usecols=columns, dtype=str)


def _seconds(times: pd.Series) -> pd.Series:
    """SS:DD:SS -> saniye. GTFS'te gece yarısını aşan seferler 24'ten büyük saat taşır."""
    parts = times.str.strip().str.split(":", expand=True).astype(float)
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def stop_service(gtfs_path: Path, settings: StopSettings | None = None) -> pd.DataFrame:
    """Durak başına hafta içi öğle hizmeti: sefer ve hat sayısı, ortalama bekleme.

    Bir hattın beklemesi sefer aralığının yarısıdır (yolcu rastgele gelir),
    `max_wait_min` ile sınırlıdır. Durağın beklemesi, hatların sefer
    sayısıyla ağırlıklı ortalamasıdır. Seferin son durağı sayılmaz: orada
    yolcu iner, beklemez.
    """
    settings = settings or StopSettings()
    with zipfile.ZipFile(gtfs_path) as archive:
        stops = _read_table(archive, "stops.txt", ["stop_id", "stop_name", "stop_lat", "stop_lon"])
        calendar = _read_table(archive, "calendar.txt", ["service_id", "wednesday"])
        routes = _read_table(archive, "routes.txt", ["route_id", "route_type"])
        trips = _read_table(archive, "trips.txt", ["route_id", "service_id", "trip_id"])
        weekday = set(calendar.loc[calendar["wednesday"] == "1", "service_id"])
        kept_routes = set(routes.loc[~routes["route_type"].isin(EXCLUDED_ROUTE_TYPES), "route_id"])
        trips = trips[trips["service_id"].isin(weekday) & trips["route_id"].isin(kept_routes)]
        if trips.empty:
            raise ValueError("GTFS tarifesinde hafta içi yüzey seferi yok.")
        times = _read_table(archive, "stop_times.txt", ["trip_id", "departure_time", "stop_id", "stop_sequence"])

    times = times[times["trip_id"].isin(set(trips["trip_id"]))].dropna(subset=["departure_time"])
    sequence = times["stop_sequence"].astype(int)
    times = times[sequence < sequence.groupby(times["trip_id"]).transform("max")]
    seconds = _seconds(times["departure_time"])
    times = times[(seconds >= settings.start_hour * 3600) & (seconds < settings.end_hour * 3600)]
    times = times.merge(trips[["trip_id", "route_id"]], on="trip_id")

    per_route = times.groupby(["stop_id", "route_id"]).size().rename("n").reset_index()
    window_min = (settings.end_hour - settings.start_hour) * 60
    per_route["n_wait"] = per_route["n"] * np.minimum(window_min / per_route["n"] / 2, settings.max_wait_min)
    grouped = per_route.groupby("stop_id")
    service = pd.DataFrame({"sefer_sayisi": grouped["n"].sum(), "hat_sayisi": grouped.size()})
    service["bekleme_dk"] = grouped["n_wait"].sum() / service["sefer_sayisi"]

    stops = stops.drop_duplicates("stop_id").merge(service, left_on="stop_id", right_index=True, how="left")
    stops[["sefer_sayisi", "hat_sayisi"]] = stops[["sefer_sayisi", "hat_sayisi"]].fillna(0).astype(int)
    stops[["stop_lat", "stop_lon"]] = stops[["stop_lat", "stop_lon"]].astype(float)
    return stops.rename(columns={"stop_id": "durak_id", "stop_name": "durak_adi",
                                 "stop_lat": "enlem", "stop_lon": "boylam"}).reset_index(drop=True)


def stop_risk(hvi: pd.Series, wait_min: pd.Series, settings: StopSettings | None = None) -> pd.Series:
    """Durak riski (0-100): HVI (0-100) ile beklemenin (dk) ağırlıklı geometrik ortalaması.

    Geometrik ortalama, sıcak ama sık otobüslü durağın da serin ama seyrek
    otobüslü durağın da tek başına en üste çıkmasını engeller. Taban, HVI'deki
    gibi en düşük değerin skoru sıfırlamasını önler.
    """
    settings = settings or StopSettings()
    scale = lambda x: COMPONENT_FLOOR + (1 - COMPONENT_FLOOR) * x.clip(0, 1)  # noqa: E731
    heat, wait = scale(hvi / 100), scale(wait_min / settings.max_wait_min)
    return 100 * heat ** (1 - settings.wait_weight) * wait ** settings.wait_weight


def score_stops(stops: pd.DataFrame, roads: gpd.GeoDataFrame, year: str, crs: str,
                settings: StopSettings | None = None) -> gpd.GeoDataFrame:
    """Durakları en yakın puanlı yola bağlar ve riski hesaplar.

    Analiz alanının dışında kalan ya da öğle seferi olmayan duraklar
    çıktıda yer almaz.
    """
    settings = settings or StopSettings()
    columns = {f"hvi_percentage_{year}": "hvi", f"lst_mean_{year}": "lst_ort", f"ndvi_mean_{year}": "ndvi_ort",
               "mahalle_adi": "mahalle_adi", "ilce_adi": "ilce_adi"}
    scored = roads.loc[roads[f"hvi_percentage_{year}"].notna(), [*columns, "geometry"]].rename(columns=columns)
    points = gpd.GeoDataFrame(stops, geometry=gpd.points_from_xy(stops["boylam"], stops["enlem"]), crs="EPSG:4326")
    joined = gpd.sjoin_nearest(points.to_crs(crs), scored.to_crs(crs), how="inner",
                               max_distance=settings.max_road_distance_m, distance_col="yol_uzaklik_m")
    # Eşit uzaklıktaki yollar satırı çoğaltır; en riskli yol kalır.
    joined = joined.sort_values("hvi", ascending=False).drop_duplicates("durak_id").drop(columns="index_right")
    joined = joined[joined["sefer_sayisi"] > 0].copy()
    joined["durak_riski"] = stop_risk(joined["hvi"], joined["bekleme_dk"], settings)
    return joined.sort_values(["durak_riski", "durak_id"], ascending=[False, True]).reset_index(drop=True)


def top_share_stability(scored: pd.DataFrame, settings: StopSettings | None = None, share: float = 0.10) -> pd.Series:
    """Bekleme ağırlığı 0,25-0,75 arasında değişirken durağın en riskli `share` içinde kalma oranı."""
    settings = settings or StopSettings()
    count = max(1, int(np.ceil(len(scored) * share)))
    weights = np.linspace(0.25, 0.75, 11)
    hits = sum((stop_risk(scored["hvi"], scored["bekleme_dk"], StopSettings(
        max_wait_min=settings.max_wait_min, wait_weight=float(w))).rank(ascending=False, method="first") <= count
    ).astype(int) for w in weights)
    return hits / len(weights)


def demand_cells(roads: gpd.GeoDataFrame, stops: gpd.GeoDataFrame,
                 settings: StopSettings | None = None) -> gpd.GeoDataFrame:
    """Durakların yürüme mesafesindeki kare hücreler ve yaklaşık nüfusları.

    Yolların 150 m tamponları çakıştığı için yol nüfusları toplanamaz.
    Hücre, en yakın yolun nüfus yoğunluğunu alır; `cell_m` içinde yolu
    olmayan hücre boş sayılır.
    """
    settings = settings or StopSettings()
    size, reach = settings.cell_m, int(np.ceil(settings.walk_m / settings.cell_m))
    base = np.floor(np.c_[stops.geometry.x, stops.geometry.y] / size).astype(int)
    steps = np.arange(-reach, reach + 1)
    offsets = np.array([(i, j) for i in steps for j in steps])
    cells = np.unique((base[:, None, :] + offsets[None, :, :]).reshape(-1, 2), axis=0)
    centres = (cells + 0.5) * size
    grid = gpd.GeoDataFrame(geometry=gpd.points_from_xy(centres[:, 0], centres[:, 1]), crs=stops.crs)
    density = roads.loc[roads["nufus_yogunlugu"].notna(), ["nufus_yogunlugu", "geometry"]].to_crs(stops.crs)
    joined = gpd.sjoin_nearest(grid, density, how="inner", max_distance=size)
    grid["nufus"] = joined.groupby(level=0)["nufus_yogunlugu"].mean() * (size / 1000) ** 2
    return grid[grid["nufus"] > 0].reset_index(drop=True)


def _coverage(stops: gpd.GeoDataFrame, cells: gpd.GeoDataFrame, walk_m: float) -> list[np.ndarray]:
    """Her durak için yürüme mesafesindeki (kuş uçuşu) hücrelerin sıra numaraları."""
    stop_index, cell_index = cells.sindex.query(stops.geometry, predicate="dwithin", distance=walk_m)
    order = np.argsort(stop_index, kind="stable")
    return np.split(cell_index[order], np.searchsorted(stop_index[order], np.arange(1, len(stops))))


def _benefit(selected: list[int], covered: list[np.ndarray], risk: np.ndarray, people: np.ndarray) -> np.ndarray:
    """Seçilen duraklarla her hücrenin ulaştığı en yüksek durak riski."""
    best = np.zeros(len(people))
    for s in selected:
        best[covered[s]] = np.maximum(best[covered[s]], risk[s])
    return best


def _upper_bound(covered: list[np.ndarray], risk: np.ndarray, people: np.ndarray, count: int,
                 target: float, iterations: int = 400) -> float:
    """Hiçbir `count` duraklık seçimin geçemeyeceği fayda (Lagrange gevşetmesi).

    Her λ ≥ 0 için Σλ + (en büyük `count` adet Σ(nüfus·risk - λ)⁺) geçerli bir
    üst sınırdır; alt-gradyan adımları yalnızca sınırı sıkılaştırır.
    """
    owner = np.repeat(np.arange(len(covered)), [len(c) for c in covered])
    cell = np.concatenate(covered)
    value = people[cell] * risk[owner]
    lam = np.zeros(len(people))
    np.maximum.at(lam, cell, value)
    lam /= 2
    best, step = float("inf"), 1.0
    for k in range(iterations):
        surplus = value - lam[cell]
        positive = surplus > 0
        totals = np.bincount(owner[positive], weights=surplus[positive], minlength=len(covered))
        top = np.argpartition(-totals, count - 1)[:count]
        bound = float(lam.sum() + totals[top].sum())
        best = min(best, bound)
        chosen = np.zeros(len(covered), dtype=bool)
        chosen[top] = True
        gradient = 1.0 - np.bincount(cell[positive & chosen[owner]], minlength=len(people))
        norm = float(gradient @ gradient)
        if norm == 0 or bound <= target:
            break
        if k and k % 40 == 0:
            step /= 2
        lam = np.maximum(lam - step * (bound - target) / norm * gradient, 0)
    return max(best, target)


def select_shelters(stops: gpd.GeoDataFrame, cells: gpd.GeoDataFrame, count: int,
                    settings: StopSettings | None = None) -> tuple[pd.DataFrame, dict]:
    """`count` gölgelik için durak seçer: Σ nüfus × (erişilen en yüksek durak riski) en büyük olsun.

    Amaç fonksiyonu alt-modülerdir; her adımda en çok kazandıran durağı eklemek
    en iyinin en az %63'ünü (1 - 1/e) garanti eder. Özetteki
    `en_iyiye_gore_en_az_oran` eldeki çözüm için hesaplanan daha sıkı orandır
    (bkz. _upper_bound). Yalnızca `min_trips` şartını sağlayan duraklar adaydır.
    """
    settings = settings or StopSettings()
    stops = stops[stops["sefer_sayisi"] >= settings.min_trips].reset_index(drop=True)
    if not 0 < count <= len(stops):
        raise ValueError(f"Gölgelik sayısı 1 ile {len(stops)} arasında olmalı: {count}")
    risk, people = stops["durak_riski"].to_numpy() / 100, cells["nufus"].to_numpy()
    covered = _coverage(stops, cells, settings.walk_m)
    best = np.zeros(len(people))

    def gain(s: int) -> float:
        c = covered[s]
        return float(people[c] @ np.maximum(risk[s] - best[c], 0))

    # Kazanç yalnızca azalabildiği için eski değer üst sınırdır; yeniden
    # hesaplanan aday hâlâ en üstteyse ötekilere bakmaya gerek yoktur.
    heap = [(-gain(s), s) for s in range(len(stops))]
    heapq.heapify(heap)
    selected, gains, new_people = [], [], []
    while len(selected) < count:
        _, s = heapq.heappop(heap)
        fresh = gain(s)
        if heap and fresh < -heap[0][0]:
            heapq.heappush(heap, (-fresh, s))
            continue
        new_people.append(float(people[covered[s]][best[covered[s]] == 0].sum()))
        best[covered[s]] = np.maximum(best[covered[s]], risk[s])
        selected.append(s)
        gains.append(fresh)

    total = float(people @ best)
    reached = lambda b: int(round(people[b > 0].sum()))  # noqa: E731
    by_risk = _benefit(list(np.argsort(-risk, kind="stable")[:count]), covered, risk, people)
    by_trips = _benefit(list(np.argsort(-stops["sefer_sayisi"].to_numpy(), kind="stable")[:count]), covered, risk, people)
    chosen = stops.iloc[selected].copy()
    chosen.insert(0, "oncelik", range(1, count + 1))
    chosen["yeni_kapsanan_nufus"] = np.round(new_people).astype(int)
    chosen["fayda_payi"] = np.array(gains) / total if total else 0.0
    summary = {
        "golgelik_sayisi": count,
        "aday_durak": len(stops),
        "kapsanan_nufus": reached(best),
        "erisim_alanindaki_nufus": int(round(people.sum())),
        "en_iyiye_gore_en_az_oran": round(total / _upper_bound(covered, risk, people, count, total), 3) if total else None,
        "karsilastirma": {
            "secim": {"fayda": round(total), "nufus": reached(best)},
            "en_riskli_duraklar": {"fayda": round(float(people @ by_risk)), "nufus": reached(by_risk)},
            "en_cok_seferli_duraklar": {"fayda": round(float(people @ by_trips)), "nufus": reached(by_trips)},
        },
    }
    return chosen, summary
