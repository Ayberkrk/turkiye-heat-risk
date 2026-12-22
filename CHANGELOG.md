# Değişiklik Geçmişi

Bu dosya, pipeline'da ve desteklenen şehirlerde yapılan önemli
değişiklikleri sürüm sürüm listeler.

## Unreleased

- **Durak ısı riski ve gölgelik yer seçimi**: `stop_heat.py`, HVI'yi otobüs
  tarifesiyle (GTFS) birleştirip durakları puanlıyor ve sınırlı sayıda gölgelik
  için durak seçiyor (`core/transit_stops.py`). 15 şehir: İzmir, İstanbul (Fatih),
  Konya, Gaziantep, Adana, Antalya, Burdur, Düzce, Erzurum, Kastamonu, Kırklareli,
  Kocaeli, Muğla, Ordu ve Eskişehir (yalnızca tramvay).
- Yürüme mesafesi kuş uçuşu değil, OSM yol ağı üzerinden (`core/walk_network.py`).
- Talep konut nüfusuna ek olarak gündüz faaliyetini de sayıyor (`core/activity.py`,
  `--activity-share`). Faaliyetin payı (0,75) İstanbul'daki 185 raylı istasyonun
  2025 yolcu sayılarıyla sınandı (`tools/calibrate_activity.py`). `ozet.json` her varsayım için seçimin ne kadarının aynı
  kaldığını veriyor.
- **Durağa erişim**: nüfusun sık seferli durağa yol ağı mesafesi ve yüzey sıcaklığı
  (`core/stop_access.py`, `erisim.csv`); 14 şehrin karşılaştırma sayfası
  (`build_stop_comparison.py`, `docs/durak-karsilastirma/`).
- `ozet.json` gölgelik sayısı arttıkça kapsanan talebi veriyor (`getiri`).
- **HVI formül sürümü 8**: OSM'deki sanayi, liman ve askeri alanlara konut nüfusu
  yazılmıyor; birimin resmi nüfusu konut hücrelerine dağılıyor. Fabrika bölgeleri
  olduğundan riskli çıkıyordu. 70 şehrin tamamı yeniden üretildi, skorlar 2.1.2 ile
  karşılaştırılamaz.
- `pipeline.py --from-roads`: uydu adımlarını atlayıp yalnızca HVI ve sonrasını üretir.
- Durak haritalarına ana sayfadan, şehir kartlarından ve şehir haritalarından
  bağlantı var.

## 2.1.2 - 2026-12-15

- Düzeltme: veri paketindeki `enlem` ve `boylam` 1 ondalığa yuvarlanıyordu,
  yollar konumundan bulunamıyordu; artık 6 ondalık.
- Bir karosunda yıl başına 2'den az sahne olan 8 şehirde `hvi_degisim` ve
  `lst_degisim` boş; özet raporlara yıllar arası fark uyarısı,
  `turkiye_sehirler.csv` dosyasına `karo_basina_en_az_sahne` eklendi.
- Mahalle kararlılığı artık `mahalle_olasilik_ilk_yuzde10` ile gösteriliyor.
  `olasilik_ilk_5` ve `olasilik_ilk_20`, sıralanan mahalle sayısı bu eşikleri
  aşmayan şehirlerde (değer tanım gereği 1'di) boş.

## 2.1.1 - 2026-11-07

- Site artık kendi iş akışıyla (`.github/workflows/pages.yml`) yayımlanıyor;
  varsayılan Pages dağıtımı 70 şehirlik sitede 10 dakika sınırına takılıyordu.
- Antalya ve Eskişehir haritaları da açılışta Kritik ve Aşırı Kritik yolları
  gösteriyor.
- İlk Zenodo arşivi (DOI) bu sürümle oluşturuldu.
## 2.1.0 - 2026-11-07

- **70 şehrin tamamı yayında**: her şehir için harita, özet rapor ve
  Excel/CSV indirmeleri `docs/<şehir>/`, Türkiye tablosu `docs/veri/` altında
  (70 şehir, 3.619 mahalle); tam veri paketleri sürüm ekinde.
- Harita açılışta Kritik ve Aşırı Kritik katmanlarını gösteriyor ve görünür
  yollara yakınlaşıyor; dar ekranda gösterge kapalı başlıyor.
- Düzeltme: OSM'de iç içe idari sınırlar olan şehirlerde (Adana, Kayseri,
  Rize, Yalova) yol-mahalle eşlemesi satır çoğaltıp HVI adımını
  durduruyordu; yol artık içine düştüğü en küçük mahalleye atanıyor.
- `build_turkey_table.py`: üretilmiş tüm şehirlerin mahalle ve şehir tabloları
  `docs/veri/` altında tek CSV ve Excel olarak; şehir içi göreli ve şehirler
  arası karşılaştırılabilir sütunlar ayrı belirtiliyor.
- `examples/hizli_baslangic.ipynb`: yayımlanan tabloları siteden okuyan,
  Colab'da çalışan örnek defter.
- `.zenodo.json`: Zenodo GitHub entegrasyonu açıldığında sürüm arşivinin üst verisi.
- **Uçtan uca regresyon testi ve çevrimdışı demo**: gerçek İzmir verisinden
  kesilmiş ~1,7 km'lik örnek şehir (`tests/fixtures/ornek`, 3,5 MB, 604 yol)
  ile `pipeline.py` ağ bağlantısı olmadan ~6 saniyede baştan sona çalışıyor.
  `tests/test_e2e.py` sonuçları kayıtlı değerlerle karşılaştırıyor (formül
  değişikliğini yakaladığı doğrulandı); `tools/run_demo.py` aynı kurulumu
  kullanıcıya sunuyor. Bunun için `landsat.catalog` ile yerel bir STAC sahne
  listesi okunabiliyor.
- `tools/batch_cities.py`: şehirleri ayrı süreçlerde sırayla üretir, bölgesel
  OSM özütlerini paylaşır, başarısız şehri atlayıp durumu kaydeder.
- **Doğrulama ve ek duyarlılık kontrolleri** (`validation_analysis.py`):
  Landsat LST'nin NOAA GHCNh istasyon hava sıcaklığıyla sahne bazında
  karşılaştırması (`core/station_check.py`; İzmir'de 37 çift, gün içi anomali
  korelasyonu 0,61, 2026 geçiş günleri 0,3-0,6 °C daha sıcak), 10/30/50 m yol
  tamponu duyarlılığı ve 2020-2026 HVI değişiminin sıcaklık ve NDVI katkısına
  Shapley ayrıştırması (`core/sensitivity.py`).
- **Şehir veri paketi**: pipeline son adımda Excel çalışma kitabı (Özet,
  Mahalleler, İlçeler, Öncelikli yollar, Sütun sözlüğü, Kaynaklar ve lisans),
  CSV'ler, GeoPackage (yollar + mahalle poligonları), dört PNG görsel ve
  yazdırılabilir `ozet.html` üretiyor (`core/export.py`, `export_city.py`).
  Küçük dosyalar `docs/<şehir>/indir/` altında sitede, tam paket release
  zip'inde. Paket OSM türevi olduğu için ODbL 1.0 altında.
- **Landsat pencere okuma**: bantlar tam sahne yerine şehir penceresi olarak
  HTTP Range ile okunuyor; pikseller tam sahnedekiyle birebir aynı. İzmir'in
  iki yıllık ilk çalıştırması ~3 saat/6 GB'tan ~12,5 dakika/0,5 GB'a indi.
  `SCENE_FETCH_VERSION` 3.
- **Belirsizlik analizi pipeline'da**: `pipeline.py` varsayılan olarak 500
  koşu yürütür (`--uncertainty-runs 0` ile atlanır). İzmir 2026: mahalle
  sıralaması sağlam (ilk beş mahalle koşuların %96-98'inde ilk 20'de), yol
  sıralaması oynak (varsayılan ilk %10'un yalnızca %35'i kararlı).
- **Barındırılan harita verisi yarıya indi**: yol açıklamaları dosya başına
  bir sözlükle sıkıştırılıp tarayıcıda geri kuruluyor, koordinatlar 5 ondalığa
  yuvarlanıyor. `docs/izmir/data` 80 MB'tan 37 MB'a indi.
- Haritanın göstergesine ve şehirler sayfasına indirme bağlantıları eklendi.
- `pyproject.toml` (editable kurulum, pytest yol ayarı) ve CI'da Python 3.12,
  3.13, 3.14 matrisi (#32). 3.11, numpy 2.5 ve rasterio 1.5 nedeniyle desteklenmiyor.
- README yeniden düzenlendi: kim için ne var, veri indirme, hızlı başlangıç,
  akış şeması; bulgular sürüm 7 ve belirsizlik sonuçlarıyla güncellendi.
- **Yol ölçeğinde nüfus yoğunluğu**: maruziyet bileşeni artık mahalle/ilçe
  sabiti değil; Meta ve CIESIN'in 30 m HRSL nüfus ızgarası (CC BY 4.0)
  adapter'ın resmi nüfusuna birim birim kalibre edilip yolun 150 m
  çevresinde ölçülüyor (`core/population_grid.py`). Izgara penceresi HTTP
  üzerinden okunur, sabitlenmiş sürüm `v1.5.69`. İzmir'de eski yoğunlukla
  sıra korelasyonu 0,93, log varyansın %20'si mahalle içinde. Eski değer
  `nufus_yogunlugu_birim` sütununda; `population_grid: false` ile kapatılır.
  `HVI_FORMULA_VERSION` 7'ye çıktı, skorlar önceki sürümle karşılaştırılamaz.
- **Belirsizlik ve duyarlılık analizi**: `uncertainty_analysis.py`, ölçekleme,
  ağırlık, birleştirme, taban ve bileşen seçimi kararlarını Monte Carlo ile
  değiştirip yol ve mahalle başına sıra aralığı, ilk %10'a girme olasılığı
  ve kararların birinci derece duyarlılık indekslerini raporluyor
  (`core/uncertainty.py`).
- Şehir config doğrulaması artık coğrafi veya metre cinsinden olmayan CRS'leri
  reddediyor; UTM CRS'inin bbox merkezinin dilimiyle uyumunu da denetliyor.

## v2.0.0 - 2026-10-03

HVI formülü değişti; skorlar, kategoriler ve sıralamalar v1.x ile
karşılaştırılamaz. `HVI_FORMULA_VERSION` 4'e çıktı, eski önbellekler
otomatik yenilenir. Yayınlanan haritaların hangi formülle üretildiği
`manifest.json` içindeki `hvi_formula_version` alanından okunabilir.

- **Gruplu HVI**: dokuz bileşenin düz geometrik ortalaması yerine bileşenler
  Tehlike, Maruziyet ve Kırılganlık gruplarında (grup içi aritmetik ortalama)
  toplanıp gruplar geometrik ortalamayla birleştiriliyor. Düz yapıda tek
  sıcaklık bileşeni endeksin 1/9'uydu ve ilişkili bileşenler aynı sinyali
  iki kez sayıyordu; artık her grubun payı 1/3. Grup skorları
  `group_<grup>_<yıl>` sütunlarıyla çıktıya yazılıyor.
- **Grup skorları yeniden ölçekleniyor**: ortalaması dar bir bantta kalan
  grup (İzmir'de kırılganlık) sıralamayı hiç etkilemiyordu (sıra
  korelasyonu 0,00). Grup skorları birleştirilmeden önce yılların ortak
  dağılımına göre 0-1'e çekiliyor; etki 0,23'e çıktı.
- **İzmir yeniden üretildi** (24 sahne, medyan kompozit). 2020-2026 ortalama
  yüzey sıcaklığı farkı +0,47 °C; v1.x'teki +3,29 °C tek sahne kaynaklıydı.
- **Aykırı değere dayanıklı ölçekleme**: bileşenler min-max yerine %2-%98
  yüzdelik aralığına göre ölçekleniyor.
- **Ayırt etmeyen bileşenler endekse alınmıyor**: tek ilçeli şehirlerde
  sabit kalan ilçe düzeyi bileşenler grup ortalamasını seyreltmiyor.
  Demografisi eşlenmemiş yollar eskisi gibi skorsuz kalır.
- Çok yıllı analiz modülü (`core/impact_analysis.py`) artık ana endeksle
  aynı birleştirme fonksiyonunu kullanıyor; ağırlık profilleri bileşen
  ağırlığını grup içinde, ortalamasını grup ağırlığı olarak uygular.
- **Ayarlanabilir sezon**: Landsat sahne arama penceresi kodda sabit
  (1 Temmuz - 31 Ağustos) olmak yerine `landsat.season_start` /
  `season_end` ile şehir bazında ayarlanabiliyor; varsayılan değişmedi.
- **Hata düzeltmesi (çoklu sahne kompoziti)**: aynı karonun farklı tarihli
  sahneleri aynı ızgarada gelmez; başlangıç noktası yüzlerce metre kayar,
  boyut birkaç piksel değişir. Kompozit bunları olduğu gibi üst üste
  koyuyordu: boyutlar farklıysa çöküyor, tesadüfen eşitse kayık pikselleri
  sessizce aynı piksel sayıyordu (İzmir 2020'de 900 m). Sahneler artık
  kompozitten önce ortak bir ızgaraya oturtuluyor. `MOSAIC_VERSION` 2.
- Mozaik artık tam Landsat sahnesini değil yalnızca şehir bbox'ını (1 km
  payla) okuyor; bellek ve disk kullanımı bir büyüklük mertebesi düşüyor.
- **Hata düzeltmesi**: Landsat bantları arama anında bir kez imzalanıyordu;
  Planetary Computer imzası yaklaşık 45 dakika geçerli olduğu için uzun süren
  indirmelerde kalan dosyalar 403 ile düşüyordu. Her bant artık indirilmeden
  hemen önce yeniden imzalanıyor.
- İndirme geçici ağ hatalarında (okuma zaman aşımı, bağlantı kopması) dört
  kereye kadar yeniden deniyor ve veriyi önce `.part` dosyasına yazıyor;
  onlarca bantlık bir indirmede tek bir kopma artık pipeline'ı düşürmüyor.
- Şehirler sayfası (`docs/index.html`) her haritanın hangi formül sürümüyle
  üretildiğini manifest'ten okuyup eski kalanları işaretliyor; şehirler
  artık skora göre sıralanmıyor (yüzdeler şehirler arasında karşılaştırılamaz).
- **Eskişehir henüz yeniden üretilmedi**: `docs/eskisehir` v1.x formülü ve
  tek sahne yöntemiyle duruyor, sayfada "eski formül" olarak işaretli.
- README: termal bandın 100 m gerçek çözünürlüğü, yüzey ve hava sıcaklığı
  farkı, endeksin sağlık verisiyle doğrulanmadığı ve şehirler arası
  karşılaştırma sınırı açıkça yazıldı.
- `compute_heat_vulnerability_index` için ilk uçtan uca (sentetik) testler.

## v1.9.0 - 2026-09-26

- **Çok yıllı analiz paketi**: `analyze_pipeline.py` ve `core/impact_analysis.py`.
  Üç veya daha fazla yıl için ERA5-Land hava anomalisiyle düzeltilmiş LST/HVI
  zaman serisi, tampon (10/30/50 m) ve ağırlık profili duyarlılığı (Spearman
  ve en üst ondalık örtüşmesi), ilçe 65+ oranıyla yakınsaklık kontrolü ve
  varsayımları görünür ağaçlandırma/gölgeleme senaryoları üretir. Hava
  düzeltmesindeki β katsayısı varsayımdır, senaryolar ölçülmüş etki değildir
  (bkz. README). Ana HVI haritasını değiştirmez; `roads_with_hvi.geojson`
  çıktısına `ilce_adi` eklendiği için `HVI_FORMULA_VERSION` 2'ye çıktı ve eski
  önbellekler otomatik yenilenir.
- Analiz modülü için testler eklendi; sıra korelasyonu scipy gerektirmeden
  hesaplanıyor (scipy bağımlılık listesinde yoktu, temiz kurulumda çöküyordu).
- OSM kapsamını yeniden ölçüp ilçe yaş sayımları doğrulanmış Afyonkarahisar,
  Aksaray, Aydın, Düzce, Giresun, Nevşehir ve Siirt şehirlerini ekle (toplam
  70). Aydın kaydının veri yılı 2022 raporunun yayın yılı değil 2021 ADNKS
  yılı olarak düzeltildi.
- 18 eski adaydan yedisi kentsel çekirdek bbox'larıyla %60 kapsam eşiğini
  geçti; 11 aday halen kapsam veya OSM merkez ilçe eşlemesi koşulunu geçemedi.
- Yeni şehirler için katkı kılavuzu ilçe düzeyinde yaş sayımı şartını
  açıkça belirtiyor; il oranlarıyla yedekleme yeni kayıtlar için kabul edilmiyor.

## v1.8.0 - 2026-09-25

- 57 yeni şehir eklendi (toplam 63): her biri iki CSV (`ilce_nufus.csv`,
  `sege_2022_ilce.csv`) ve ince bir `adapter.py` ile. Kaynaklar, kapsanan
  ilçeler ve gerçek OSM ile ölçülen HVI kapsamı
  `docs/turkiye-ilce-yas-verisi-taramasi.md` kayıt sayfasında.
- **Kapsam denetimi**: `core/coverage.py` ve `validate_city.py --osm-coverage`
  bbox'taki yolların kaçının demografisi eşlenmiş bir mahalleye düştüğünü
  gerçek OSM özütüyle ölçer (eşik %60). Gerçek OSM'de denenen şehirlerin
  önemli bölümünde kapsam sıfırdı (ilçe adı ya da bbox uyuşmazlığı); HVI
  aşamasında boş dizide Jenks hatasıyla çöküyordu. Kapsamı %60'ın altında
  kalan 18 aday elendi.
- `tools/fit_city_bbox.py`: bbox'ı ilçenin tamamından ya da elle yazılmış
  koordinat karesinden değil, yoğun mahalle kümesinden çizer ve kapsamı
  ölçer.
- **Adapter düzeltmesi**: Merkez ilçe OSM'de "<İl> Merkez", CSV'de "Merkez"
  (ya da tersi) yazıldığında hiçbir mahalle eşleşmiyordu. Ortak modül artık
  bunu, yalnızca tek adaylı ve belirsizlik olmayan durumda eşler. Geçersiz
  OSM poligonları (ör. Kars) artık okumayı çökertmiyor.
- **Veri düzeltmeleri**: SEGE `KADEME`/`IL_ICI_SIRALAMA` alanları resmi PDF'e
  göre düzeltildi (Diyarbakır Yenişehir, Eskişehir Tepebaşı, Iğdır, Kırıkkale,
  Muğla Menteşe, Samsun İlkadım) ve `KADEME` skor eşiklerinden bir testle
  doğrulanıyor. İlçe çocuk oranı il ortalamasından inandırıcı olmayacak
  kadar sapan Kırklareli, Ağrı, Iğdır ve Karaman için il düzeyi 0-14/65+
  oranları kullanıldı.
- 47 şehir tek ilçe kapsar: nüfus yoğunluğu, yaşlı/çocuk oranı ve SEGE
  bileşenleri bu şehirlerde sabittir (bkz. README sınırlamalar).

## v1.7.0 - 2026-09-25

- Üç yeni şehir eklendi: **Antalya** (Muratpaşa + Konyaaltı + Kepez +
  Döşemealtı + Aksu), **Mersin** (Yenişehir + Akdeniz + Mezitli +
  Toroslar) ve **Adana** (Seyhan + Yüreğir + Çukurova + Sarıçam) - hepsi
  TÜİK-statik-CSV şablonuyla, aynı `mediterranean` OSM özütünü paylaşarak.
  İlçe nüfusları (ADNKS 2025) il toplamına tam eşit çıkana kadar
  doğrulandı (Adana'da iki kaynak arasındaki çelişki bu toplam kontrolüyle
  çözüldü); il düzeyi 0-14/65+ oranları üç yaş grubunun il toplamına
  eşitliği kontrol edilerek alındı; SEGE-2022 skorları resmi PDF'ten
  makine okumasıyla aktarıldı (elle yazılmadı). bbox'lar yoğun-mahalle
  yöntemiyle çizildi ve yalnızca CSV'deki ilçelerle kesiştiği gerçek OSM
  verisiyle doğrulandı; her üç şehirde `build_neighborhood_layer` gerçek
  veriyle sıfır NaN üretti. Landsat/HVI pipeline'ı bu şehirler için henüz
  çalıştırılmadı.
- Ortak TÜİK-şablonu mantığı `core/ilce_table_adapter.py`'ye alındı;
  Eskişehir ve Şanlıurfa adapter'ları ince sarmalayıcıya dönüştü (kod
  kopyası yerine). Şanlıurfa'nın çıktısı gerçek OSM verisiyle refactor
  öncesi/sonrası birebir aynı (`assert_frame_equal`). CSV'de olmayan bir
  ilçenin mahalleleri bbox'a girerse artık bir UYARI basılıyor (önceden o
  yollar sessizce HVI'dan dışlanıyordu).
- **Veri düzeltmesi**: Şanlıurfa'nın `COCUK_ORAN`'ı TÜİK'in 0-17 tanımlı
  %43,3'ü idi (projenin 0-14 tanımıyla uyumsuz); gerçek il 0-14 oranı
  %36,79 ile değiştirildi (yaşlı %4,51). Eskişehir'in oranları da
  gerçek 2025 değerlerine çekildi (çocuk %16,45 -> %16,11, yaşlı %13,05 ->
  %13,72). `docs/eskisehir/` altındaki yayınlanmış çıktı eski oranlarla
  üretilmişti, bir sonraki `--force` çalıştırmasında yenilenir.
- Gece ısı adası (MODIS) çıktıları da artık sürüm damgalı önbellek
  kullanıyor ve `--force` ile yeniden üretilebiliyor (#18).
- Yeni testler: ortak modülün davranışı (konumsal mahalle-ilçe eşlemesi,
  Türkçe isim normalizasyonu, yoğunluk formülü, eksik-ilçe uyarısı) ve
  repoyla gelen tüm şehir CSV'lerinin bütünlüğü (oran birimi, ilçe
  eşleşmesi, SEGE aralığı).

## v1.6.0 - 2026-09-23

- `landsat.max_cloud_cover` ve `landsat.max_scenes_per_tile` artık config
  doğrulamasında kontrol ediliyor - `max_scenes_per_tile: 0` gibi bir
  değer önceden sahne seçimini sessizce boşaltıp hatayı çok daha geç,
  anlaşılmaz bir noktada (mozaikleme aşamasında) veriyordu. (#15)
- Üretilen her HVI haritasının (`output/<sehir>_hvi_map.html` ve
  `docs/<sehir>/index.html`) yanına, o haritayı hangi şehir config'i,
  yıllar, Landsat sahneleri ve formül/önbellek sürümleriyle üretildiğini
  kaydeden bir `manifest.json`/`<sehir>_hvi_manifest.json` yazılıyor
  (bkz. README "Tekrar üretilebilirlik"). (#16)

## v1.5.0 - 2026-09-19

- Repo `izmir-heat-risk` -> `turkiye-heat-risk` olarak yeniden
  adlandırıldı - artık tek şehre özel olmayan bir isim (üçüncü şehir bu
  sürümde eklendi). README/CI workflow'undaki hardcode repo adı
  referansları (badge URL'i, docker tag'i, klonlama komutu) güncellendi.
- Üçüncü şehir olarak **Şanlıurfa** eklendi (Haliliye + Eyyübiye +
  Karaköprü çekirdeği), Eskişehir'in TÜİK-statik-CSV şablonuyla - CKAN
  portalı olmayan HERHANGİ bir Türkiye şehri için şablonun tekrar
  kullanılabilir olduğunu kanıtlar. Nüfus (ADNKS 2025), yaşlı oranı
  (TÜİK 2025) ve SEGE-2022 skorları resmi kaynaklardan (bkz.
  `src/cities/sanliurfa/adapter.py` docstring'i - kaynaklar ve bilinen
  bir kapsam sınırlaması: il düzeyinde 0-14 yaş yayını bulunamadığı için
  TÜİK'in kendi 0-17 "çocuk nüfus" tanımı kullanıldı). bbox, idari ilçe
  sınırları yerine (Harran ovasına uzanan geniş kırsal alanı dışarıda
  bırakmak için) gerçek kentsel mahalle kümesi baz alınarak belirlendi.

## v1.4.0 - 2026-09-18

- Bozuk/eksik alanlı `config.yaml` dosyaları için anlaşılır hata
  mesajları üretildi (`core/city_config.py`) - önceden belirsiz bir
  `KeyError`/`TypeError` ile patlıyordu.

## v1.3.0 - 2026-09-17

- OSM centroid hesaplamasındaki gerçek bir CRS hatası düzeltildi:
  coğrafi (derece) CRS'te centroid almak büyük/simetrik olmayan
  poligonlarda merkezi sistematik kaydırıyordu (`osm_amenities.py`,
  `load_health_points`/`load_building_centroids`).
  Landsat sahne seçimine çoklu-sahne medyan kompozit eklendi (tek
  sahneye kıyasla tek-günlük anomalilerin etkisini azaltır).
  Dockerfile'a rasterio için eksik `libexpat1`/`libgomp1` sistem
  kütüphaneleri eklendi - CI'a eklenen yeni `docker` job'ının build
  sırasında yakaladığı ilk gerçek bug.
  `validate_city.py`'a adapter/EPSG doğrulaması eklendi, test kapsamı
  genişletildi.

## v1.2.0 - 2026-09-16

- CI eklendi (GitHub Actions, `pytest` job'ı). `map_builder.py` için
  test kapsamı genişletildi. Bağımlılıklara üst sınır (`requirements.txt`)
  ve İzmir'in eski `aegean-latest.osm.pbf` dosya adı için tekilleştirilmiş
  bir geriye dönük uyumluluk yolu eklendi.

## v1.1.0 - 2026-09-14

- `core/roads.py`, `core/text_utils.py` ve `core/osm_amenities.py` hiç
  test kapsamında değildi; ortak (yıl bazlı değil) min-max risk skoru
  ölçeklemesi, Türkçe karakter normalizasyonu ve OSM `other_tags`
  ayrıştırması için testler eklendi.

## v1.0.0 - 2026-09-12

İlk sürüm: uçtan uca çalışan pipeline (Landsat LST/NDVI -> OSM yol ağı ->
9 bileşenli geometrik ortalama Isı Hassasiyet Endeksi -> interaktif Folium
haritası), şehir bazlı mimari (`src/core/` şehirden bağımsız,
`src/cities/<sehir>/` izole), iki referans şehir (İzmir: CKAN tabanlı
adapter; Eskişehir: TÜİK-statik-CSV şablonu), sürüm damgalı önbellek
(`core/cache.py`), iki farklı harita çıktısı (çevrimdışı tek dosya +
GitHub Pages için fetch tabanlı bölünmüş sürüm), Landsat QA_PIXEL piksel
düzeyinde bulut maskesi ve ilk test paketi.
