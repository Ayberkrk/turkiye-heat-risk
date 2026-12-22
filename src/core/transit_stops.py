"""Toplu taşıma duraklarının ısı riski ve gölgelik yer seçimi.

HVI yol segmentlerini puanlar; oysa sıcağa uzun süre maruz kalan, durakta
bekleyen yolcudur. Bu modül bir GTFS tarifesini mevcut HVI çıktısıyla
birleştirip iki soruyu yanıtlar:

1. Hangi durakta beklemek en riskli? `durak_riski`, durağın bulunduğu yolun
   HVI'si ile öğle saatlerindeki ortalama beklemenin geometrik ortalamasıdır.
2. K gölgelik nereye konmalı? Herkes, yürüme mesafesindeki gölgelikli
   durakların en risklisi kadar fayda sağlar; toplam fayda en büyüklenir
   (ağırlıklı maksimum kapsama). En riskli K durağı seçmek, birbirine komşu
   duraklara yığılıp aynı insanları tekrar tekrar kapsardı. Yürüme mesafesi
   OSM yol ağı üzerindendir (core/walk_network.py).

Durak düzeyinde biniş sayısı açık veri değildir. Talep, çevrede yaşayan nüfus
ile gündüz faaliyetinin (core/activity.py) karışımıdır. Sefer sayısı talep
yerine konmaz: bekleme sefer sayısıyla ters orantılı olduğundan ikisinin
çarpımı yalnızca durağın hat sayısını verirdi.
"""

from __future__ import annotations

import csv
import heapq
import io
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import geopandas as gpd
import numpy as np
import pandas as pd

from core.activity import cell_activity, without_residents
from core.hvi import COMPONENT_FLOOR
from core.walk_network import WalkNetwork

# GTFS route_type: 3 otobüs, 11 troleybüs, 7xx genişletilmiş otobüs türleri. Metro, tramvay,
# tren ve vapurda yolcu istasyonda ya da iskelede bekler; gölgelik kararı durak için verilir.
BUS_ROUTE_TYPE = re.compile(r"3|11|7\d\d")
CURVE_COUNTS = (10, 25, 50, 100, 200, 400)
TRAM_ROUTE_TYPE = re.compile(r"0|9\d\d")

_KENTKART = ("Tarife: kk-gtfs (CC0), Kentkart verisinden topluluk tarafından derlenmiştir; resmi belediye "
             "GTFS'i değildir.")
_KENTKART_URL = "https://github.com/Egezenn/kk-gtfs/raw/main/data/{}.zip"
_IBB = "https://data.ibb.gov.tr/dataset/8540e256-6df5-4719-85bc-e64e91508ede/resource/"


@dataclass(frozen=True)
class Feed:
    url: str | dict[str, str] | None  # zip adresi, tablo adı -> CSV adresi, ya da yalnızca yerel dosya
    attribution: str
    official: bool = True
    route_type: re.Pattern = BUS_ROUTE_TYPE


# Şehir config.yaml'ına konmaz: config HVI önbelleğinin parmak izine girer ve HVI'yi
# etkilemeyen bir adres değişikliği tüm endeksi yeniden hesaplatırdı.
GTFS_FEEDS = {
    "izmir": Feed("https://www.eshot.gov.tr/gtfs/bus-eshot-gtfs.zip",
                  "Tarife: ESHOT GTFS, İzmir Büyükşehir Belediyesi Açık Veri Portalı."),
    "istanbul": Feed({
        "calendar": _IBB + "6c9623b1-3858-4b37-b936-8ffa78de2a69/download/calendar.csv",
        "routes": _IBB + "46dbe388-c8c2-45c4-ac72-c06953de56a2/download/routes.csv",
        "stops": _IBB + "2299bc82-983b-4bdf-8520-5cef8c555e29/download/stops.csv",
        "trips": _IBB + "7ff49bdd-b0d2-4a6e-9392-b598f77f5070/download/trips.csv",
        "stop_times": _IBB + "23778613-16fe-4d30-b8b8-8ca934ed2978/download/stop_times.csv",
    }, "Tarife: İETT GTFS, İBB Açık Veri Portalı."),
    "konya": Feed("https://acikveri.konya.bel.tr/dataset/c2e034e6-e015-49c6-8eec-6e2f7de9c105/resource/"
                  "c1d5a1a4-87c4-4a1d-9f4e-e1807a5b0d6e/download/gtfs_11_2026.zip",
                  "Tarife: Konya Büyükşehir Belediyesi Açık Veri Portalı (CC BY 4.0)."),
    "gaziantep": Feed("https://acikveri.gaziantep.bel.tr/dataset/12d26c98-edc5-4be3-8988-c753764b84f4/resource/"
                      "b3254aa0-359e-4b7c-87a3-d5d56ad27353/download/gtfs.zip",
                      "Tarife: Gaziantep Büyükşehir Belediyesi Açık Veri Portalı."),
    # Otobüs tarifesi yok; durakları açık havada olduğu için tramvay tek başına puanlanır.
    "eskisehir": Feed(None, "Tarife: ESTRAM tramvay GTFS'i, Ayberk Korkmaz tarafından derlenmiştir; resmi belediye "
                      "GTFS'i değildir.", official=False, route_type=TRAM_ROUTE_TYPE),
    **{city: Feed(_KENTKART_URL.format(city), _KENTKART, official=False)
       for city in ("adana", "antalya", "burdur", "duzce", "erzurum", "kastamonu", "kirklareli", "kocaeli",
                    "mugla", "ordu")},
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
    # Talepte gündüz faaliyetinin payı; kalanı çevrede yaşayan nüfustur. İstanbul'da 185 raylı
    # istasyonun 2025 yolcu sayıları 0,92-0,98'i en iyi bulur (%95 aralık 0,67-1,00); 0,75 görülmemiş
    # ilçeleri neredeyse aynı doğrulukla tahmin eder. Otobüs durağı konuta daha bağlı ve OSM başka
    # şehirlerde daha eksik olduğu için aralığın alt yanı seçildi (tools/calibrate_activity.py).
    activity_share: float = 0.75


def _open_table(archive: zipfile.ZipFile, name: str, columns: list[str], **options):
    """Tabloyu arşivin neresinde olursa olsun okur; bazı yayıncılar dosyaları alt klasöre
    koyar, İETT ise .csv uzantısı ve noktalı virgül kullanır. Olmayan sütun atlanır."""
    matches = [n for n in archive.namelist() if PurePosixPath(n).stem == name
               and PurePosixPath(n).suffix in {".txt", ".csv"} and not PurePosixPath(n).name.startswith("._")]
    if len(matches) != 1:
        raise ValueError(f"GTFS arşivinde tek bir {name} tablosu bekleniyordu, {len(matches)} bulundu.")
    with archive.open(matches[0]) as raw:
        header = raw.readline().decode("utf-8-sig")
    separator = ";" if header.count(";") > header.count(",") else ","
    present = {c.strip() for c in next(csv.reader([header], delimiter=separator))}
    text = io.TextIOWrapper(archive.open(matches[0]), encoding="utf-8-sig")
    return pd.read_csv(text, usecols=[c for c in columns if c in present], sep=separator, dtype=str,
                       skipinitialspace=True, **options)


def _seconds(times: pd.Series) -> pd.Series:
    """SS:DD:SS -> saniye. GTFS'te gece yarısını aşan seferler 24'ten büyük saat taşır."""
    parts = times.str.strip().str.split(":", expand=True)
    if parts.shape[1] < 3:  # parçadaki bütün saatler boş
        return pd.Series(np.nan, index=times.index)
    parts = parts.apply(pd.to_numeric, errors="coerce")
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def _degrees(values: pd.Series) -> pd.Series:
    """Ondalık derece. İBB dosyalarında ayırıcı bozuktur: 410.191.700.005.564 = 41,0191700005564
    ve 409.385 = 40,9385. Türkiye'de iki koordinat da iki basamaklıdır."""
    number = pd.to_numeric(values, errors="coerce")
    broken = values.str.count(r"\.").gt(1) | number.ge(100)
    digits = values.str.replace(".", "", regex=False)
    return number.where(~broken, pd.to_numeric(digits.str[:2] + "." + digits.str[2:], errors="coerce"))


def _fill_times(times: pd.DataFrame) -> pd.Series:
    """Boş ara durak saatlerini bilinen iki saat arasında durak sırasına göre doldurur.

    `times` sefere ve sıraya göre dizili olmalıdır. GTFS yalnızca ilk ve son
    durağın saatini zorunlu tutar; İETT ara durakları boş bırakır.
    """
    seconds = times["saniye"]
    if seconds.notna().all():
        return seconds
    position = pd.Series(np.arange(len(times), dtype=float), index=times.index)
    known = pd.DataFrame({"s": seconds, "p": position.where(seconds.notna())})
    before, after = known.groupby(times["sefer"]).ffill(), known.groupby(times["sefer"]).bfill()
    gap = (after["p"] - before["p"]).replace(0, np.nan)
    return (before["s"] + (after["s"] - before["s"]) * ((position - before["p"]) / gap)).fillna(before["s"])


def _boardings(archive: zipfile.ZipFile, trips: pd.DataFrame, settings: StopSettings) -> pd.DataFrame:
    """Penceredeki kalkışlar: durak, hat, saniye. Seferin son durağı yoktur, orada yolcu iner."""
    trip_index = pd.Index(trips["trip_id"])
    chunks = []
    # Büyük şehirlerde tablo milyonlarca satırdır; metin sütunları parça parça sayıya çevrilir.
    for chunk in _open_table(archive, "stop_times", ["trip_id", "departure_time", "stop_id", "stop_sequence"],
                             chunksize=500_000):
        trip = trip_index.get_indexer(chunk["trip_id"])
        chunk, trip = chunk[trip >= 0], trip[trip >= 0]
        chunks.append(pd.DataFrame({"sefer": trip, "sira": chunk["stop_sequence"].astype(int).to_numpy(),
                                    "stop_id": chunk["stop_id"].to_numpy(),
                                    "saniye": _seconds(chunk["departure_time"]).to_numpy()}))
    times = pd.concat(chunks, ignore_index=True).sort_values(["sefer", "sira"], ignore_index=True)
    times["saniye"] = _fill_times(times)
    last = times["sefer"].ne(times["sefer"].shift(-1))
    times = times[~last & times["saniye"].between(settings.start_hour * 3600, settings.end_hour * 3600,
                                                  inclusive="left")]
    times = times.assign(hat=trips["hat"].to_numpy()[times["sefer"]])
    # Aynı kalkış bazı tarifelerde iki kez yazılıdır; bekleme olduğundan kısa çıkardı.
    return times.drop_duplicates(["stop_id", "hat", "saniye"])[["stop_id", "hat", "saniye"]]


def stop_service(gtfs_path: Path, settings: StopSettings | None = None,
                 route_type: re.Pattern = BUS_ROUTE_TYPE) -> pd.DataFrame:
    """Durak başına hafta içi öğle hizmeti (varsayılan: otobüs): sefer ve hat sayısı, ortalama bekleme.

    Bir hattın beklemesi sefer aralığının yarısıdır (yolcu rastgele gelir),
    `max_wait_min` ile sınırlıdır. Durağın beklemesi, hatların sefer
    sayısıyla ağırlıklı ortalamasıdır. Hat, yolcunun gördüğü hat numarasıdır:
    İETT her güzergâh değişkenine ayrı `route_id` verir.
    """
    settings = settings or StopSettings()
    with zipfile.ZipFile(gtfs_path) as archive:
        stops = _open_table(archive, "stops", ["stop_id", "stop_name", "stop_lat", "stop_lon"])
        calendar = _open_table(archive, "calendar", ["service_id", "wednesday"])
        routes = _open_table(archive, "routes", ["route_id", "route_type", "route_short_name"])
        trips = _open_table(archive, "trips", ["route_id", "service_id", "trip_id"])
        weekday = set(calendar.loc[calendar["wednesday"] == "1", "service_id"])
        short = routes["route_short_name"] if "route_short_name" in routes else pd.Series(None, index=routes.index)
        routes["hat"] = short.where(short.notna(), routes["route_id"])
        routes = routes[routes["route_type"].str.fullmatch(route_type)]
        trips = trips[trips["service_id"].isin(weekday)].merge(routes[["route_id", "hat"]], on="route_id")
        if trips.empty:
            raise ValueError("GTFS tarifesinde hafta içi uygun sefer yok.")
        times = _boardings(archive, trips.drop_duplicates("trip_id"), settings)

    per_line = times.groupby(["stop_id", "hat"]).size().rename("n").reset_index()
    window_min = (settings.end_hour - settings.start_hour) * 60
    per_line["n_wait"] = per_line["n"] * np.minimum(window_min / per_line["n"] / 2, settings.max_wait_min)
    grouped = per_line.groupby("stop_id")
    service = pd.DataFrame({"sefer_sayisi": grouped["n"].sum(), "hat_sayisi": grouped.size()})
    service["bekleme_dk"] = grouped["n_wait"].sum() / service["sefer_sayisi"]

    stops = stops.drop_duplicates("stop_id").merge(service, left_on="stop_id", right_index=True, how="left")
    stops[["sefer_sayisi", "hat_sayisi"]] = stops[["sefer_sayisi", "hat_sayisi"]].fillna(0).astype(int)
    stops["stop_lat"], stops["stop_lon"] = _degrees(stops["stop_lat"]), _degrees(stops["stop_lon"])
    stops = stops.dropna(subset=["stop_lat", "stop_lon"])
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


def mix_demand(cells: gpd.GeoDataFrame, activity_share: float) -> np.ndarray:
    """Nüfus ile faaliyetin karışımı, kişi eşdeğeri. Toplamı her payda toplam nüfusa eşittir."""
    people, activity = cells["nufus"].to_numpy(), cells["faaliyet"].to_numpy()
    if not activity.sum() or not people.sum():
        return people + activity
    return (1 - activity_share) * people + activity_share * activity * people.sum() / activity.sum()


def demand_cells(roads: gpd.GeoDataFrame, stops: gpd.GeoDataFrame, settings: StopSettings | None = None,
                 places: gpd.GeoDataFrame | None = None,
                 non_residential: gpd.GeoDataFrame | None = None) -> gpd.GeoDataFrame:
    """Durakların çevresindeki kare hücreler: yaşayan nüfus, faaliyet ve ikisinin karışımı `talep`.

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
    grid["nufus"] = grid["nufus"].fillna(0.0)
    grid["nufus"] = without_residents(grid, non_residential)
    grid["faaliyet"] = cell_activity(grid, places, size) if places is not None else 0.0
    grid = grid[(grid["nufus"] > 0) | (grid["faaliyet"] > 0)].reset_index(drop=True)
    grid["talep"] = mix_demand(grid, settings.activity_share)
    return grid


def _coverage(stops: gpd.GeoDataFrame, cells: gpd.GeoDataFrame, walk_m: float) -> list[np.ndarray]:
    """Her durak için kuş uçuşu `walk_m` içindeki hücrelerin sıra numaraları."""
    stop_index, cell_index = cells.sindex.query(stops.geometry, predicate="dwithin", distance=walk_m)
    order = np.argsort(stop_index, kind="stable")
    return np.split(cell_index[order], np.searchsorted(stop_index[order], np.arange(1, len(stops))))


def candidate_stops(stops: gpd.GeoDataFrame, settings: StopSettings | None = None) -> gpd.GeoDataFrame:
    settings = settings or StopSettings()
    return stops[stops["sefer_sayisi"] >= settings.min_trips].reset_index(drop=True)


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


def _greedy(covered: list[np.ndarray], risk: np.ndarray, demand: np.ndarray, count: int) -> tuple[list[int], list[float]]:
    """Her adımda en çok kazandıran durağı ekler; seçilen duraklar ve kazançları."""
    best = np.zeros(len(demand))

    def gain(s: int) -> float:
        c = covered[s]
        return float(demand[c] @ np.maximum(risk[s] - best[c], 0))

    # Kazanç yalnızca azalabildiği için eski değer üst sınırdır; yeniden
    # hesaplanan aday hâlâ en üstteyse ötekilere bakmaya gerek yoktur.
    heap = [(-gain(s), s) for s in range(len(covered))]
    heapq.heapify(heap)
    selected, gains = [], []
    while len(selected) < count:
        _, s = heapq.heappop(heap)
        fresh = gain(s)
        if heap and fresh < -heap[0][0]:
            heapq.heappush(heap, (-fresh, s))
            continue
        best[covered[s]] = np.maximum(best[covered[s]], risk[s])
        selected.append(s)
        gains.append(fresh)
    return selected, gains


def coverage_curve(order: list[int], covered: list[np.ndarray], demand: np.ndarray) -> dict:
    """Gölgelik sayısı arttıkça kapsanan talep payı ve talebin yarısı için gereken sayı."""
    seen, reached = np.zeros(len(demand), dtype=bool), []
    for s in order:
        fresh = covered[s][~seen[covered[s]]]
        seen[fresh] = True
        reached.append(float(demand[fresh].sum()))
    share = np.cumsum(reached) / demand.sum() if demand.sum() else np.zeros(len(order))
    half = np.flatnonzero(share >= 0.5)
    return {"talep_payi": {str(n): round(float(share[n - 1]), 4) for n in CURVE_COUNTS if n <= len(order)},
            "butun_adaylar": round(float(share[-1]), 4),
            "talebin_yarisi_icin": int(half[0]) + 1 if len(half) else None}


def select_shelters(stops: gpd.GeoDataFrame, cells: gpd.GeoDataFrame, count: int,
                    settings: StopSettings | None = None, network: WalkNetwork | None = None) -> tuple[pd.DataFrame, dict]:
    """`count` gölgelik için durak seçer: Σ talep × (erişilen en yüksek durak riski) en büyük olsun.

    Amaç fonksiyonu alt-modülerdir; açgözlü seçim en iyinin en az %63'ünü
    (1 - 1/e) garanti eder. Özetteki `en_iyiye_gore_en_az_oran` eldeki çözüm
    için hesaplanan daha sıkı orandır (bkz. _upper_bound). Yalnızca
    `min_trips` şartını sağlayan duraklar adaydır. `network` verilmezse
    mesafe kuş uçuşudur.
    """
    settings = settings or StopSettings()
    stops = candidate_stops(stops, settings)
    if not 0 < count <= len(stops):
        raise ValueError(f"Gölgelik sayısı 1 ile {len(stops)} arasında olmalı: {count}")
    risk, people = stops["durak_riski"].to_numpy() / 100, cells["nufus"].to_numpy()
    demand = cells["talep"].to_numpy() if "talep" in cells else people
    if network is None:
        covered = _coverage(stops, cells, settings.walk_m)
    else:
        covered = [index for index, _ in network.distances(stops.geometry, cells.geometry, settings.walk_m)]
    # Açgözlü seçim iç içedir: ilk `count` adım seçimin kendisi, devamı daha çok gölgeliğin getirisidir.
    order, all_gains = _greedy(covered, risk, demand, len(stops))
    selected, gains = order[:count], all_gains[:count]

    seen, new_people = np.zeros(len(people), dtype=bool), []
    for s in selected:
        fresh = covered[s][~seen[covered[s]]]
        new_people.append(people[fresh].sum())
        seen[fresh] = True
    total = float(sum(gains))

    def describe(chosen: list[int]) -> dict:
        best = _benefit(chosen, covered, risk, people)
        reached = best > 0
        return {"fayda": round(float(demand @ best)), "nufus": int(round(people[reached].sum())),
                "talep_payi": round(float(demand[reached].sum() / demand.sum()), 4) if demand.sum() else 0.0}

    chosen = stops.iloc[selected].copy()
    chosen.insert(0, "oncelik", range(1, count + 1))
    chosen["yeni_kapsanan_nufus"] = np.round(new_people).astype(int)
    chosen["fayda_payi"] = np.array(gains) / total if total else 0.0
    comparison = {
        "secim": describe(selected),
        "en_riskli_duraklar": describe(list(np.argsort(-risk, kind="stable")[:count])),
        "en_cok_seferli_duraklar": describe(list(np.argsort(-stops["sefer_sayisi"].to_numpy(), kind="stable")[:count])),
    }
    summary = {
        "golgelik_sayisi": count,
        "aday_durak": len(stops),
        "kapsanan_nufus": comparison["secim"]["nufus"],
        "kapsanan_talep_payi": comparison["secim"]["talep_payi"],
        "erisim_alanindaki_nufus": int(round(people.sum())),
        "en_iyiye_gore_en_az_oran": round(total / _upper_bound(covered, risk, demand, count, total), 3) if total else None,
        "karsilastirma": comparison,
        "getiri": coverage_curve(order, covered, demand),
    }
    return chosen, summary


def selection_robustness(stops: gpd.GeoDataFrame, cells: gpd.GeoDataFrame, count: int, settings: StopSettings,
                         network: WalkNetwork) -> dict[str, float]:
    """Varsayımlar tek tek değişince seçimin ne kadarının aynı kaldığı (0-1)."""
    stops = candidate_stops(stops, settings)
    walks = {"yurume_200_m": 200.0, "yurume_400_m": 400.0}
    near = network.distances(stops.geometry, cells.geometry, max(settings.walk_m, *walks.values()))
    within = lambda limit: [index[distance <= limit] for index, distance in near]  # noqa: E731
    risk = stops["durak_riski"].to_numpy() / 100
    covered, demand = within(settings.walk_m), mix_demand(cells, settings.activity_share)
    base = set(_greedy(covered, risk, demand, count)[0])

    def with_wait(weight: float) -> np.ndarray:
        changed = StopSettings(max_wait_min=settings.max_wait_min, wait_weight=weight)
        return stop_risk(stops["hvi"], stops["bekleme_dk"], changed).to_numpy() / 100

    variants = {name: (within(limit), risk, demand) for name, limit in walks.items()}
    variants["kus_ucusu_mesafe"] = (_coverage(stops, cells, settings.walk_m), risk, demand)
    variants |= {f"bekleme_agirligi_{w}": (covered, with_wait(w), demand) for w in (0.25, 0.75)}
    variants |= {f"faaliyet_payi_{a}": (covered, risk, mix_demand(cells, a)) for a in (0.0, 0.5, 1.0)}
    return {name: round(len(base & set(_greedy(*v, count)[0])) / count, 2) for name, v in variants.items()}
