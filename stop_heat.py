"""Durakların ısı riskini hesaplar ve sınırlı sayıda gölgelik için durak seçer.

    python stop_heat.py --city izmir
    python stop_heat.py --city izmir --count 100 --gtfs indirilen-gtfs.zip

`pipeline.py` çıktısını (`roads_with_hvi.geojson`), aynı şehrin OSM özütünü ve
bir GTFS tarifesini kullanır; uydu verisi indirmez. Tarife adresi `GTFS_FEEDS` tablosundadır;
tabloda olmayan şehirler için `--gtfs` ile yerel dosya verilir.
Yeni şehirden sonra `build_docs_index.py` ana sayfadaki bağlantıyı ekler.
Yöntem ve sınırlamalar: src/core/transit_stops.py.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from datetime import date
from html import escape
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import folium  # noqa: E402
import geopandas as gpd  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import requests  # noqa: E402
import shapely  # noqa: E402

from core.activity import load_activity_places, load_non_residential  # noqa: E402
from core.cache import atomic_output_path  # noqa: E402
from core.city_config import CityConfig, load_city_config  # noqa: E402
from core.export import SITE_URL  # noqa: E402
from core.map_builder import add_stop_map_link  # noqa: E402
from core.paths import DOCS_DIR, city_data_proc, resolve_pbf_path  # noqa: E402
from core.stop_access import (  # noqa: E402
    FAR_M,
    SUBURBAN_RAIL_CITIES,
    cell_area,
    load_rail_stops,
    measure_access,
    neighbourhood_table,
    population_cells,
)
from core.transit_stops import (  # noqa: E402
    BUS_ROUTE_TYPE,
    GTFS_FEEDS,
    TRAM_ROUTE_TYPE,
    StopSettings,
    candidate_stops,
    demand_cells,
    score_stops,
    select_shelters,
    selection_robustness,
    stop_service,
    top_share_stability,
)
from core.walk_network import WalkNetwork, load_walk_lines  # noqa: E402

COLUMNS = ["durak_id", "durak_adi", "mahalle_adi", "ilce_adi", "enlem", "boylam", "durak_riski", "kararlilik", "hvi",
           "lst_ort", "ndvi_ort", "bekleme_dk", "sefer_sayisi", "hat_sayisi"]
DIGITS = {"enlem": 6, "boylam": 6, "durak_riski": 1, "kararlilik": 2, "hvi": 1, "lst_ort": 1, "ndvi_ort": 3,
          "bekleme_dk": 1, "fayda_payi": 4}
LIMITATIONS = [
    "Otobüs durağı düzeyinde biniş verisi açık değil. Talebin %75'i OSM'deki gündüz faaliyeti (okul, hastane, iş, "
    "alışveriş, aktarma), %25'i çevrede yaşayan nüfustur; bu pay İstanbul raylı istasyon yolcu sayılarına dayanır, başka "
    "şehirlerde sınanmadı.",
    "OSM'de eksik çizilmiş semtlerde faaliyet ve yaya yolu olduğundan az görünür.",
    "Nüfus uydudan görülen binalara dağıtılmıştır; OSM'de sanayi, liman ya da askeri alan olarak çizilmemiş iş yerlerine "
    "konut nüfusu düşebilir.",
    "Mevcut gölgelikler tarifede yok; seçilen durakta zaten gölgelik olabilir, sahada kontrol edilmelidir.",
    "Bekleme tarifeden tahmindir, gecikmeleri içermez.",
    "Yüzey sıcaklığı hissedilen sıcaklık değildir ve yaklaşık 100 m çözünürlüktedir.",
]
BUS_ONLY = "Yalnızca otobüs durakları puanlanır; metro, tramvay, tren ve vapur dışarıdadır."
TRAM_ONLY = "Yalnızca tramvay durakları puanlanır; otobüs tarifesi olmadığı için sonuç şehrin toplu taşımasını temsil etmez."
MAX_SHELTERS = 50
# Durak çevresindeki yolların tamamı okunsun diye eklenen pay (derece, ~1 km).
MARGIN_DEG = 0.01


def default_count(candidates: int) -> int:
    """50 gölgelik, küçük şehirde aday durakların onda biri: 111 duraklı şehirde 50 seçim önceliklendirme olmazdı."""
    return max(1, min(MAX_SHELTERS, candidates // 10))


def _download(url: str, target: Path) -> None:
    print(f"Tarife indiriliyor: {url}")
    with requests.get(url, stream=True, timeout=120) as response:
        response.raise_for_status()
        with open(target, "wb") as out:
            for chunk in response.iter_content(1 << 20):
                out.write(chunk)


def download_gtfs(config: CityConfig) -> Path:
    if config.city_id not in GTFS_FEEDS:
        raise SystemExit(f"{config.name}: tanımlı GTFS tarifesi yok. --gtfs ile dosya verin.")
    url = GTFS_FEEDS[config.city_id].url
    target = city_data_proc(config.city_id) / "gtfs.zip"
    if target.exists():
        return target
    if url is None:
        raise SystemExit(f"{config.name} tarifesinin indirme adresi yok. --gtfs ile dosya verin.")
    target.parent.mkdir(parents=True, exist_ok=True)
    with atomic_output_path(target) as temporary:
        if isinstance(url, str):
            _download(url, temporary)
        else:
            with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
                for table, address in url.items():
                    part = target.with_name(f"gtfs_{table}.part")
                    try:
                        _download(address, part)
                        archive.write(part, f"{table}.csv")
                    finally:
                        part.unlink(missing_ok=True)
    return target


def build_map(stops: gpd.GeoDataFrame, chosen: gpd.GeoDataFrame, config: CityConfig, summary: dict,
              settings: StopSettings, network: WalkNetwork, access: gpd.GeoDataFrame | None = None) -> folium.Map:
    """En riskli %10 durak, seçilen gölgelik yerleri, onlara yürünebilen sokaklar ve durağa uzak sıcak alanlar."""
    streets = gpd.GeoSeries(network.reached_streets(chosen.geometry, settings.walk_m), crs=chosen.crs)
    streets = gpd.GeoSeries([shapely.union_all(streets.simplify(2).to_numpy())], crs=chosen.crs).to_crs("EPSG:4326")
    top = stops.head(summary["ilk_yuzde10_durak"]).to_crs("EPSG:4326")
    chosen = chosen.to_crs("EPSG:4326")
    fmap = folium.Map(tiles="OpenStreetMap", prefer_canvas=True, control_scale=True)
    west, south, east, north = chosen.total_bounds
    fmap.fit_bounds([[south, west], [north, east]])
    folium.GeoJson(
        shapely.to_geojson(shapely.set_precision(streets.iloc[0], 1e-5)), name=f"Gölgeliğe {settings.walk_m:.0f} m yürüme",
        style_function=lambda _: {"color": "#1b4965", "weight": 4, "opacity": 0.45}, interactive=False,
    ).add_to(fmap)
    problem = access[access["uzak"] & access["sicak"]] if access is not None else ()
    if len(problem):
        area = gpd.GeoSeries([cell_area(problem, settings.cell_m)], crs=access.crs).to_crs("EPSG:4326").iloc[0]
        folium.GeoJson(
            shapely.to_geojson(shapely.set_precision(area, 1e-5)), name=f"Sıcak ve sık durağa {FAR_M:.0f} m'den uzak",
            style_function=lambda _: {"color": "#7b2d8b", "weight": 0, "fillColor": "#7b2d8b", "fillOpacity": 0.35},
            interactive=False,
        ).add_to(fmap)
    risky = folium.FeatureGroup(name=f"En riskli %10 durak ({len(top):,})".replace(",", ".")).add_to(fmap)
    for row in top.itertuples():
        folium.CircleMarker(
            [row.geometry.y, row.geometry.x], radius=3, weight=0, fill=True, fill_color="#c2410c", fill_opacity=0.75,
            tooltip=f"{escape(row.durak_adi)}<br>Durak riski {row.durak_riski:.0f}/100",
        ).add_to(risky)
    shelters = folium.FeatureGroup(name=f"Önerilen gölgelik ({len(chosen)})").add_to(fmap)
    for row in chosen.itertuples():
        where = [row.geometry.y, row.geometry.x]
        folium.CircleMarker(
            where, radius=7, weight=2, color="#ffffff", fill=True, fill_color="#1b4965", fill_opacity=1,
            tooltip=f"{row.oncelik}. {escape(row.durak_adi)}",
            popup=folium.Popup(
                f"<b>{row.oncelik}. {escape(row.durak_adi)}</b><br>{escape(str(row.mahalle_adi))}, "
                f"{escape(str(row.ilce_adi))}<br>Durak riski: {row.durak_riski:.0f}/100<br>Yolun HVI'si: {row.hvi:.0f}/100"
                f"<br>Ortalama bekleme: {row.bekleme_dk:.0f} dk<br>Öğle seferi: {row.sefer_sayisi}"
                f"<br>Yeni ulaşılan nüfus: ~{row.yeni_kapsanan_nufus:,}".replace(",", "."), max_width=280),
        ).add_to(shelters)
    folium.LayerControl(collapsed=False).add_to(fmap)
    access_note, access_link = "", ""
    if "erisim" in summary:
        away = summary["erisim"]["uzak_ve_sicak_nufus_payi"] * 100
        access_note = (f"<br>Mor alanlar: şehrin sıcak yarısında ve sık seferli durağa {FAR_M:.0f} m'den uzak; "
                       f"nüfusun %{away:.0f} kadarı burada yaşıyor.")
        access_link = ' · <a href="erisim.csv">Mahallelere göre erişim</a>'
    people = f"{round(summary['kapsanan_nufus'], -3):,}".replace(",", ".")
    fmap.get_root().html.add_child(folium.Element(
        '<div style="position:fixed;left:12px;bottom:28px;z-index:999;max-width:min(330px,70vw);background:#fffdf9;'
        'padding:10px 14px;border:1px solid #ccc;font:13px/1.45 system-ui,sans-serif">'
        f"<b>{escape(config.name)}: hangi {"tramvay durağına" if summary["durak_turu"] == "tramvay" else "durağa"} gölgelik?</b><br>{len(chosen)} gölgelik, {settings.walk_m:.0f} m yürüme "
        f"mesafesinde yaklaşık {people} sakine ve tahmini talebin %{summary['kapsanan_talep_payi'] * 100:.0f} kadarına ulaşır."
        f"{access_note}<br><small>Biniş verisi ve mevcut gölgelikler hesaba katılmadı; "
        f"sahada doğrulanmalıdır. {escape(summary['kaynak'])} © OpenStreetMap katkıcıları.</small><br>"
        f'<a href="{SITE_URL}/{config.city_id}/">Isı haritası</a> · <a href="golgelik_onerisi.csv">Öneri listesi</a> · '
        f'<a href="duraklar.csv">Tüm duraklar</a>{access_link} · <a href="{SITE_URL}/">Şehirler</a></div>'))
    title = folium.Element(f"<title>{escape(config.name)} durak ısı riski</title>")
    fmap.get_root().header.add_child(title)
    return fmap


def city_access(city_id: str, roads: gpd.GeoDataFrame, service: pd.DataFrame, year: str, settings: StopSettings,
                pbf_path: Path) -> tuple[gpd.GeoDataFrame, dict]:
    """Bütün analiz alanında sık seferli durağa yürüme mesafesi (bkz. core/stop_access.py)."""
    west, south, east, north = roads.to_crs("EPSG:4326").total_bounds
    bounds = (west - MARGIN_DEG, south - MARGIN_DEG, east + MARGIN_DEG, north + MARGIN_DEG)
    cells = population_cells(roads, year, settings.cell_m, load_non_residential(pbf_path, bounds))
    inside = service["boylam"].between(bounds[0], bounds[2]) & service["enlem"].between(bounds[1], bounds[3])
    served = service[inside & (service["sefer_sayisi"] > 0)]
    points = gpd.GeoSeries(gpd.points_from_xy(served["boylam"], served["enlem"]), crs="EPSG:4326").to_crs(roads.crs)
    rail = load_rail_stops(pbf_path, bounds, city_id in SUBURBAN_RAIL_CITIES).geometry.to_crs(roads.crs)
    often = points[(served["sefer_sayisi"] >= settings.min_trips).to_numpy()]
    network = WalkNetwork.from_lines(load_walk_lines(pbf_path, bounds), roads.crs)
    join = lambda bus: gpd.GeoSeries(pd.concat([bus, rail], ignore_index=True), crs=roads.crs)  # noqa: E731
    cells, summary = measure_access(cells, join(often), join(points), network)
    return cells, summary | {"rayli_durak": len(rail)}


def run(city_id: str, count: int | None = None, gtfs: Path | None = None, year: str | None = None,
        out_dir: Path | None = None, settings: StopSettings | None = None) -> dict:
    settings = settings or StopSettings()
    config = load_city_config(city_id)
    roads_path = city_data_proc(city_id) / "roads_with_hvi.geojson"
    if not roads_path.exists():
        raise SystemExit(f"{roads_path} yok. Önce `pipeline.py --city {city_id}` çalıştırın.")
    roads = gpd.read_file(roads_path)
    year = year or max(m.group(1) for c in roads.columns if (m := re.fullmatch(r"hvi_percentage_(\d{4})", c)))

    feed = GTFS_FEEDS.get(city_id)
    route_type = feed.route_type if feed else BUS_ROUTE_TYPE
    service = stop_service(gtfs or download_gtfs(config), settings, route_type)
    stops = score_stops(service, roads, year, config.crs, settings)
    stops["kararlilik"] = top_share_stability(stops, settings)
    west, south, east, north = stops.to_crs("EPSG:4326").total_bounds
    bounds = (west - MARGIN_DEG, south - MARGIN_DEG, east + MARGIN_DEG, north + MARGIN_DEG)
    pbf_path = resolve_pbf_path(city_id)
    cells = demand_cells(roads, stops, settings, load_activity_places(pbf_path, bounds),
                         load_non_residential(pbf_path, bounds))
    network = WalkNetwork.from_lines(load_walk_lines(pbf_path, bounds), config.crs)
    count = count or default_count(len(candidate_stops(stops, settings)))
    chosen, summary = select_shelters(stops, cells, count, settings, network)
    top_count = int(np.ceil(len(stops) * 0.10))
    tram = route_type is TRAM_ROUTE_TYPE
    summary |= {
        "ayni_kalan_secim": selection_robustness(stops, cells, count, settings, network),
        "sehir": config.name, "yil": year, "uretim_tarihi": date.today().isoformat(),
        "tarifedeki_durak": len(service), "puanlanan_durak": len(stops), "ilk_yuzde10_durak": top_count,
        "ilk_yuzde10_kararli_pay": round(float((stops["kararlilik"].head(top_count) >= 0.9).mean()), 3),
        "ayarlar": settings.__dict__, "sinirlamalar": [TRAM_ONLY if tram else BUS_ONLY, *LIMITATIONS],
        "durak_turu": "tramvay" if tram else "otobüs",
        "kaynak": feed.attribution if feed else f"Tarife: {gtfs.name if gtfs else None}",
        "resmi_tarife": feed.official if feed else None,
    }

    # Yalnızca tramvay tarifesi olan şehirde otobüsle ulaşılan herkes "uzak" görünürdü.
    access = None
    if not tram:
        access, summary["erisim"] = city_access(city_id, roads.to_crs(config.crs), service, year, settings, pbf_path)

    out_dir = out_dir or DOCS_DIR / city_id / "duraklar"
    out_dir.mkdir(parents=True, exist_ok=True)
    stops[COLUMNS].round(DIGITS).to_csv(out_dir / "duraklar.csv", index=False)
    chosen[["oncelik", *COLUMNS, "yeni_kapsanan_nufus", "fayda_payi"]].round(DIGITS).to_csv(
        out_dir / "golgelik_onerisi.csv", index=False)
    (out_dir / "ozet.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if access is not None:
        neighbourhood_table(access).to_csv(out_dir / "erisim.csv", index=False)
    build_map(stops, chosen, config, summary, settings, network, access).save(out_dir / "index.html")
    if out_dir == DOCS_DIR / city_id / "duraklar":
        add_stop_map_link(city_id)
    return summary | {"klasor": str(out_dir)}


def main() -> None:
    defaults = StopSettings()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--city", default="izmir", help="src/cities/<şehir>/config.yaml içindeki şehir kimliği")
    parser.add_argument("--gtfs", type=Path, help="Yerel GTFS zip dosyası; verilmezse tanımlı adresten indirilir")
    parser.add_argument("--count", type=int,
                        help="Yerleştirilecek gölgelik sayısı (varsayılan 50, en çok aday durakların onda biri)")
    parser.add_argument("--year", help="HVI yılı; varsayılan en yenisi")
    parser.add_argument("--walk", type=float, default=defaults.walk_m, help="Yürüme mesafesi, m (varsayılan 300)")
    parser.add_argument("--wait-weight", type=float, default=defaults.wait_weight,
                        help="Durak riskinde beklemenin ağırlığı, 0-1 (varsayılan 0,5)")
    parser.add_argument("--activity-share", type=float, default=defaults.activity_share,
                        help="Talepte gündüz faaliyetinin payı, 0-1 (0: yalnızca konut nüfusu; varsayılan 0,75)")
    args = parser.parse_args()
    if not (0 <= args.wait_weight <= 1 and 0 <= args.activity_share <= 1) or args.walk <= 0:
        parser.error("--wait-weight ve --activity-share 0-1 arasında, --walk pozitif olmalı")
    summary = run(args.city, args.count, args.gtfs, args.year,
                  settings=StopSettings(walk_m=args.walk, wait_weight=args.wait_weight,
                                             activity_share=args.activity_share))
    print(f"{summary['sehir']} {summary['yil']}: {summary['puanlanan_durak']:,} durak puanlandı")
    for name, r in summary["karsilastirma"].items():
        print(f"  {name:26} {r['nufus']:>9,} kişi   fayda {r['fayda']:>9,}")
    print(f"  Seçim, olabilecek en iyinin en az %{summary['en_iyiye_gore_en_az_oran'] * 100:.0f}'i")
    if "erisim" in summary:
        e = summary["erisim"]
        print(f"  Sık durağa {FAR_M:.0f} m'den uzak nüfus %{e['uzak_nufus_payi']['400'] * 100:.0f}, "
              f"sıcak yarıda olanı %{e['uzak_ve_sicak_nufus_payi'] * 100:.0f}; uzak-yakın yüzey sıcaklığı farkı {e['lst_farki_uzak_yakin']} °C")
    print("  Varsayım değişince aynı kalan seçim: "
          + ", ".join(f"{name} %{share * 100:.0f}" for name, share in summary["ayni_kalan_secim"].items()))
    print(f"Çıktılar: {summary['klasor']}")


if __name__ == "__main__":
    main()
