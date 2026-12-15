"""Durakların ısı riskini hesaplar ve sınırlı sayıda gölgelik için durak seçer.

    python stop_heat.py --city izmir
    python stop_heat.py --city izmir --count 100 --gtfs indirilen-gtfs.zip

`pipeline.py` çıktısını (`roads_with_hvi.geojson`) ve bir GTFS tarifesini
kullanır; uydu verisi indirmez. Tarife adresi `GTFS_FEEDS` tablosundadır;
tabloda olmayan şehirler için `--gtfs` ile yerel dosya verilir.
Yöntem ve sınırlamalar: src/core/transit_stops.py.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from html import escape
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import folium  # noqa: E402
import geopandas as gpd  # noqa: E402
import numpy as np  # noqa: E402
import requests  # noqa: E402

from core.cache import atomic_output_path  # noqa: E402
from core.city_config import CityConfig, load_city_config  # noqa: E402
from core.paths import DOCS_DIR, city_data_proc, city_data_raw  # noqa: E402
from core.transit_stops import (  # noqa: E402
    GTFS_FEEDS,
    StopSettings,
    demand_cells,
    score_stops,
    select_shelters,
    stop_service,
    top_share_stability,
)

COLUMNS = ["durak_id", "durak_adi", "mahalle_adi", "ilce_adi", "enlem", "boylam", "durak_riski", "kararlilik", "hvi",
           "lst_ort", "ndvi_ort", "bekleme_dk", "sefer_sayisi", "hat_sayisi"]
DIGITS = {"enlem": 6, "boylam": 6, "durak_riski": 1, "kararlilik": 2, "hvi": 1, "lst_ort": 1, "ndvi_ort": 3,
          "bekleme_dk": 1, "fayda_payi": 4}
LIMITATIONS = [
    "Durak düzeyinde biniş verisi açık değil; talep, çevrede yaşayan nüfustur. Aktarma merkezleri ve iş bölgeleri "
    "olduğundan düşük görünür.",
    "Mevcut gölgelikler tarifede yok; seçilen durakta zaten gölgelik olabilir, sahada kontrol edilmelidir.",
    "Bekleme tarifeden tahmindir, gecikmeleri içermez.",
    "Yüzey sıcaklığı hissedilen sıcaklık değildir ve yaklaşık 100 m çözünürlüktedir.",
    "Yürüme mesafesi kuş uçuşudur.",
]


def download_gtfs(config: CityConfig) -> Path:
    if config.city_id not in GTFS_FEEDS:
        raise SystemExit(f"{config.name}: tanımlı GTFS tarifesi yok. --gtfs ile dosya verin.")
    url, _ = GTFS_FEEDS[config.city_id]
    target = city_data_raw(config.city_id) / "gtfs.zip"
    if target.exists():
        return target
    print(f"Tarife indiriliyor: {url}")
    target.parent.mkdir(parents=True, exist_ok=True)
    with requests.get(url, stream=True, timeout=120) as response, atomic_output_path(target) as temporary:
        response.raise_for_status()
        with open(temporary, "wb") as out:
            for chunk in response.iter_content(1 << 20):
                out.write(chunk)
    return target


def build_map(stops: gpd.GeoDataFrame, chosen: gpd.GeoDataFrame, config: CityConfig, summary: dict,
              settings: StopSettings) -> folium.Map:
    """En riskli %10 durak ile seçilen gölgelik yerleri."""
    top = stops.head(summary["ilk_yuzde10_durak"]).to_crs("EPSG:4326")
    chosen = chosen.to_crs("EPSG:4326")
    fmap = folium.Map(tiles="OpenStreetMap", prefer_canvas=True, control_scale=True)
    west, south, east, north = chosen.total_bounds
    fmap.fit_bounds([[south, west], [north, east]])
    risky = folium.FeatureGroup(name=f"En riskli %10 durak ({len(top):,})".replace(",", ".")).add_to(fmap)
    for row in top.itertuples():
        folium.CircleMarker(
            [row.geometry.y, row.geometry.x], radius=3, weight=0, fill=True, fill_color="#c2410c", fill_opacity=0.75,
            tooltip=f"{escape(row.durak_adi)}<br>Durak riski {row.durak_riski:.0f}/100",
        ).add_to(risky)
    shelters = folium.FeatureGroup(name=f"Önerilen gölgelik ({len(chosen)})").add_to(fmap)
    for row in chosen.itertuples():
        where = [row.geometry.y, row.geometry.x]
        folium.Circle(where, radius=settings.walk_m, weight=1, color="#1b4965", fill=True, fill_opacity=0.08).add_to(shelters)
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
    _, attribution = GTFS_FEEDS.get(config.city_id, ("", ""))
    people = f"{round(summary['kapsanan_nufus'], -3):,}".replace(",", ".")
    fmap.get_root().html.add_child(folium.Element(
        '<div style="position:fixed;left:12px;bottom:28px;z-index:999;max-width:min(330px,70vw);background:#fffdf9;'
        'padding:10px 14px;border:1px solid #ccc;font:13px/1.45 system-ui,sans-serif">'
        f"<b>{escape(config.name)}: hangi durağa gölgelik?</b><br>{len(chosen)} gölgelik, {settings.walk_m:.0f} m içinde "
        f"yaklaşık {people} kişiye ulaşır.<br><small>Biniş verisi ve mevcut gölgelikler hesaba katılmadı; sahada "
        f"doğrulanmalıdır. {escape(attribution)} © OpenStreetMap katkıcıları.</small></div>"))
    title = folium.Element(f"<title>{escape(config.name)} durak ısı riski</title>")
    fmap.get_root().header.add_child(title)
    return fmap


def run(city_id: str, count: int, gtfs: Path | None = None, year: str | None = None,
        out_dir: Path | None = None, settings: StopSettings | None = None) -> dict:
    settings = settings or StopSettings()
    config = load_city_config(city_id)
    roads_path = city_data_proc(city_id) / "roads_with_hvi.geojson"
    if not roads_path.exists():
        raise SystemExit(f"{roads_path} yok. Önce `pipeline.py --city {city_id}` çalıştırın.")
    roads = gpd.read_file(roads_path)
    year = year or max(m.group(1) for c in roads.columns if (m := re.fullmatch(r"hvi_percentage_(\d{4})", c)))

    service = stop_service(gtfs or download_gtfs(config), settings)
    stops = score_stops(service, roads, year, config.crs, settings)
    stops["kararlilik"] = top_share_stability(stops, settings)
    chosen, summary = select_shelters(stops, demand_cells(roads, stops, settings), count, settings)
    top_count = int(np.ceil(len(stops) * 0.10))
    summary |= {
        "sehir": config.name, "yil": year, "uretim_tarihi": date.today().isoformat(),
        "tarifedeki_durak": len(service), "puanlanan_durak": len(stops), "ilk_yuzde10_durak": top_count,
        "ilk_yuzde10_kararli_pay": round(float((stops["kararlilik"].head(top_count) >= 0.9).mean()), 3),
        "ayarlar": settings.__dict__, "sinirlamalar": LIMITATIONS,
        "kaynak": GTFS_FEEDS.get(city_id, ("", f"Tarife: {gtfs.name if gtfs else None}"))[1],
    }

    out_dir = out_dir or DOCS_DIR / city_id / "duraklar"
    out_dir.mkdir(parents=True, exist_ok=True)
    stops[COLUMNS].round(DIGITS).to_csv(out_dir / "duraklar.csv", index=False)
    chosen[["oncelik", *COLUMNS, "yeni_kapsanan_nufus", "fayda_payi"]].round(DIGITS).to_csv(
        out_dir / "golgelik_onerisi.csv", index=False)
    (out_dir / "ozet.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    build_map(stops, chosen, config, summary, settings).save(out_dir / "index.html")
    return summary | {"klasor": str(out_dir)}


def main() -> None:
    defaults = StopSettings()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--city", default="izmir", help="src/cities/<şehir>/config.yaml içindeki şehir kimliği")
    parser.add_argument("--gtfs", type=Path, help="Yerel GTFS zip dosyası; verilmezse tanımlı adresten indirilir")
    parser.add_argument("--count", type=int, default=50, help="Yerleştirilecek gölgelik sayısı (varsayılan 50)")
    parser.add_argument("--year", help="HVI yılı; varsayılan en yenisi")
    parser.add_argument("--walk", type=float, default=defaults.walk_m, help="Yürüme mesafesi, m (varsayılan 300)")
    parser.add_argument("--wait-weight", type=float, default=defaults.wait_weight,
                        help="Durak riskinde beklemenin ağırlığı, 0-1 (varsayılan 0,5)")
    args = parser.parse_args()
    if not 0 <= args.wait_weight <= 1 or args.walk <= 0:
        parser.error("--wait-weight 0-1 arasında, --walk pozitif olmalı")
    summary = run(args.city, args.count, args.gtfs, args.year,
                  settings=StopSettings(walk_m=args.walk, wait_weight=args.wait_weight))
    print(f"{summary['sehir']} {summary['yil']}: {summary['puanlanan_durak']:,} durak puanlandı")
    for name, r in summary["karsilastirma"].items():
        print(f"  {name:26} {r['nufus']:>9,} kişi   fayda {r['fayda']:>9,}")
    print(f"  Seçim, olabilecek en iyinin en az %{summary['en_iyiye_gore_en_az_oran'] * 100:.0f}'i")
    print(f"Çıktılar: {summary['klasor']}")


if __name__ == "__main__":
    main()
