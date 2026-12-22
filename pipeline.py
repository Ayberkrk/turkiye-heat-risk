"""Çok şehirli kentsel ısı adası ve Isı Hassasiyet Endeksi (HVI) analiz hattı.

Uçtan uca akış:
  1. Landsat 8/9 sahnelerini indir (Microsoft Planetary Computer)
  2. Yüzey sıcaklığı (LST) ve NDVI hesaplayıp sahneleri mozaikle
  3. OSM yol ağını çek, her yıl için LST/NDVI'yi yollara ata
  4. Nüfus yoğunluğu, yaşlı/çocuk nüfus oranı, ağaç örtüsü, sağlık/yeşil
     alan erişimi ve yapılaşma yoğunluğunu birleştiren çok bileşenli Isı
     Hassasiyet Endeksini (HVI) hesapla
  5. Yıl seçmeli, kategorilere göre tembel yüklenen interaktif harita üret
  6. Sıralamanın yöntem kararlarına dayanıklılığını ölç (belirsizlik analizi)
  7. Excel/CSV/GeoPackage/görsel/özet içeren şehir veri paketini yaz

Kullanım:
    python pipeline.py --city izmir --years 2020 2026 --main-year 2026 --open

Şehir parametreleri `src/cities/<sehir>/config.yaml` içinde tanımlanır -
yeni bir şehir eklemek için CONTRIBUTING.md'ye bakın.

Ara çıktılar `data/raw/` ve `data/processed/` altına yazılır ve zaten
mevcutlarsa yeniden hesaplanmaz - script yarıda kesilse bile kaldığı
yerden devam edebilir. Yol risk skoru ve HVI çıktıları ayrıca bir formül
sürüm numarası taşır (bkz. `core/cache.py`); kod formülü değiştirdiğinde
eski dosya otomatik geçersiz sayılır, `--force` ile de elle zorlanabilir.
"""

from __future__ import annotations

import argparse
import sys
import warnings
import webbrowser
from pathlib import Path

# pandas/geopandas'ın gürültülü uyarıları bilinçli olarak susturuluyor, ama
# hesaplama hatasına işaret edebilecek sayısal ve coğrafi uyarılar (ör.
# coğrafi CRS'te merkez noktası hesaplama) görünür bırakılıyor.
warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings("ignore", category=DeprecationWarning)

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import geopandas as gpd  # noqa: E402

from core.city_config import load_city_config  # noqa: E402
from core.export import export_city_package  # noqa: E402
from core.hvi import compute_heat_vulnerability_index  # noqa: E402
from core.map_builder import build_hvi_map  # noqa: E402
from core.night_lst import compute_neighborhood_night_lst, fetch_night_lst  # noqa: E402
from core.paths import city_data_proc, resolve_pbf_path  # noqa: E402
from core.raster import build_lst_ndvi_mosaic  # noqa: E402
from core.roads import compute_road_risk_timeseries  # noqa: E402
from core.satellite import fetch_landsat_scenes  # noqa: E402
from core.uncertainty import UncertaintySettings, run_uncertainty, write_uncertainty_outputs  # noqa: E402


def run(city_id: str, years: list[str], main_year: str, open_browser: bool,
        force: bool = False, night_lst: bool = False, refresh_osm: bool = False,
        refresh_population: bool = False, uncertainty_runs: int = UncertaintySettings.runs,
        export: bool = True, from_roads: bool = False) -> Path:
    config = load_city_config(city_id)
    print(f"Şehir: {config.name} ({city_id}) | bbox={config.bbox} | yıllar={years}")

    if from_roads:
        # Yalnızca HVI formülü değiştiğinde uydu adımları gereksizdir; ham sahneler
        # silinmişse önbellek denetimi onları yeniden indirmeye kalkardı.
        roads_path = city_data_proc(city_id) / "roads_timeseries.geojson"
        if not roads_path.exists():
            raise SystemExit(f"{roads_path} yok; --from-roads için pipeline en az bir kez tam çalışmış olmalı.")
        roads = gpd.read_file(roads_path)
        missing = [year for year in years if f"lst_mean_{year}" not in roads.columns]
        if missing:
            raise SystemExit(f"{roads_path.name} şu yılları içermiyor: {', '.join(missing)}")
    else:
        for year in years:
            fetch_landsat_scenes(config, year, main_year, force=force)
            build_lst_ndvi_mosaic(config, year, main_year, force=force)
        roads = compute_road_risk_timeseries(
            config, years, main_year, force=force, refresh_osm=refresh_osm,
        )
    compute_heat_vulnerability_index(
        config, years, roads, force=force, refresh_population=refresh_population,
    )

    if night_lst:
        # Ayrı, isteğe bağlı bir adım - MODIS gece LST'si yol bazlı HVI'nin
        # bir bileşeni değil, mahalle ölçeğinde ayrı bir katman (bkz.
        # core/night_lst.py modül docstring'i).
        pbf_path = resolve_pbf_path(config.city_id)
        night_lst_tif = fetch_night_lst(config, main_year, force=force)
        compute_neighborhood_night_lst(config, pbf_path, night_lst_tif, main_year, force=force)

    output_html = build_hvi_map(config, years, main_year, night_lst_requested=night_lst)

    if uncertainty_runs or export:
        roads_with_hvi = gpd.read_file(city_data_proc(config.city_id) / "roads_with_hvi.geojson")
    if uncertainty_runs:
        # Saniyeler-dakikalar süren, uydu verisi gerektirmeyen bir adım; veri
        # paketindeki "ilk %10'da kalma olasılığı" sütunları buradan gelir.
        result = run_uncertainty(roads_with_hvi, years, main_year, UncertaintySettings(runs=uncertainty_runs))
        write_uncertainty_outputs(config, roads_with_hvi, result)
        print(f"Belirsizlik analizi: {uncertainty_runs} koşu, varsayılan ilk %10'un "
              f"%{result['summary']['share_of_default_top10_stable_ge_90pct'] * 100:.0f}'i kararlı")
    if export:
        export_city_package(config, roads=roads_with_hvi)

    if open_browser:
        # macOS'a özel `open` komutu yerine taşınabilir yol.
        webbrowser.open(output_html.resolve().as_uri())

    return output_html


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--city", default="izmir", help="src/cities/<sehir>/config.yaml içindeki şehir kimliği")
    parser.add_argument("--years", nargs="+", default=["2020", "2026"], help="Karşılaştırılacak yıllar")
    parser.add_argument("--main-year", default="2026", help="Düz klasör yapısını kullanacak referans yıl")
    parser.add_argument("--open", action="store_true", help="Harita üretildikten sonra tarayıcıda aç")
    parser.add_argument("--force", action="store_true",
                         help="Sahne/mozaik/yol risk skoru/HVI/gece LST önbelleğini yok say, yeniden hesapla")
    parser.add_argument("--night-lst", action="store_true",
                         help="Mahalle ölçeğinde MODIS gece ısı adası katmanını da üret (isteğe bağlı, ek indirme)")
    parser.add_argument("--refresh-osm", action="store_true",
                        help="Yol analizinden önce mevcut OSM PBF özütünü URL'den yeniden indir")
    parser.add_argument("--refresh-population", action="store_true",
                        help="Adapter destekliyorsa önbelleğe alınmış nüfus/demografi tablolarını yenile")
    parser.add_argument("--uncertainty-runs", type=int, default=UncertaintySettings.runs,
                        help="Belirsizlik analizinin Monte Carlo koşu sayısı; 0 ile atlanır")
    parser.add_argument("--from-roads", action="store_true",
                        help="Uydu adımlarını atla, var olan roads_timeseries.geojson'dan devam et")
    parser.add_argument("--no-export", action="store_true",
                        help="Excel/CSV/GeoPackage/görsel veri paketini üretme")
    args = parser.parse_args()
    if args.from_roads and args.refresh_osm:
        parser.error("--from-roads yol ağını yeniden okumaz, --refresh-osm ile birlikte kullanılamaz")

    run(args.city, args.years, args.main_year, args.open, force=args.force,
        night_lst=args.night_lst, refresh_osm=args.refresh_osm,
        refresh_population=args.refresh_population, uncertainty_runs=args.uncertainty_runs,
        export=not args.no_export, from_roads=args.from_roads)


if __name__ == "__main__":
    main()
