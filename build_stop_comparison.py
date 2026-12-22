"""Durak analizi yapılmış şehirlerin karşılaştırma sayfasını üretir.

    python build_stop_comparison.py

`docs/<şehir>/duraklar/ozet.json` dosyalarını okur (bkz. stop_heat.py) ve
`docs/durak-karsilastirma/` altına bir sayfa ile CSV yazar. HVI puanları şehir
içinde ölçeklendiği için sayfada yer almaz; metre, °C ve nüfus payı kullanılır.
"""

from __future__ import annotations

import json
import sys
from html import escape
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import pandas as pd  # noqa: E402

from core.cache import atomic_output_path  # noqa: E402
from core.export import REPO_URL  # noqa: E402
from core.paths import DOCS_DIR  # noqa: E402

# Analiz alanı şehrin tamamı olmayan yerler tabloda böyle adlandırılır.
AREA_NAMES = {"istanbul": "İstanbul (Fatih)"}
PAGE = "durak-karsilastirma"
HEADERS = {
    "sehir": "Şehir", "ortanca_yurume_m": "Sık durağa ortanca yürüme (m)", "uzak_pay": "400 m'den uzak nüfus",
    "uzak_sicak_pay": "Uzak ve sıcakta yaşayan nüfus", "lst_farki": "Uzak ile yakının sıcaklık farkı (°C)",
    "golgelik": "Önerilen gölgelik", "talep_payi": "Kapsanan talep", "yari_talep": "Talebin yarısı için gölgelik",
    "tarife": "Tarife",
}
PERCENT = {"uzak_pay", "uzak_sicak_pay", "talep_payi"}


def load_rows(docs_dir: Path) -> pd.DataFrame:
    """Erişimi ölçülmüş her şehir için bir satır; en çok uzak nüfusu olan önce."""
    rows = []
    for path in sorted(docs_dir.glob("*/duraklar/ozet.json")):
        summary = json.loads(path.read_text(encoding="utf-8"))
        access = summary.get("erisim")
        if access is None:  # yalnızca tramvay tarifesi olan şehir
            continue
        rows.append({
            "sehir_id": path.parts[-3], "sehir": AREA_NAMES.get(path.parts[-3], summary["sehir"]), "ortanca_yurume_m": access["ortanca_yurume_m"],
            "uzak_pay": access["uzak_nufus_payi"]["400"], "uzak_sicak_pay": access["uzak_ve_sicak_nufus_payi"],
            "lst_farki": access["lst_farki_uzak_yakin"], "golgelik": summary["golgelik_sayisi"],
            "talep_payi": summary["kapsanan_talep_payi"], "yari_talep": summary["getiri"]["talebin_yarisi_icin"],
            "tarife": "Resmi" if summary["resmi_tarife"] else "Topluluk",
        })
    if not rows:
        raise SystemExit("Erişimi ölçülmüş şehir yok. Önce `python stop_heat.py --city <şehir>` çalıştırın.")
    table = pd.DataFrame(rows)
    table["yari_talep"] = table["yari_talep"].astype("Int64")
    return table.sort_values(["uzak_pay", "sehir"], ascending=[False, True], ignore_index=True)


def _cell(column: str, value: object) -> str:
    if pd.isna(value):
        return "ulaşılamıyor" if column == "yari_talep" else "-"
    if column in PERCENT:
        return f"%{value * 100:.0f}"
    if column == "lst_farki":
        return f"{value:+.1f}".replace(".", ",")
    return escape(str(value))


def render(table: pd.DataFrame) -> str:
    head = "".join(f'<th scope="col">{escape(label)}</th>' for label in HEADERS.values())
    body = "\n".join(
        f'<tr><th scope="row"><a href="../{row["sehir_id"]}/duraklar/">{escape(row["sehir"])}</a></th>'
        + "".join(f"<td>{_cell(column, row[column])}</td>" for column in list(HEADERS)[1:]) + "</tr>"
        for _, row in table.iterrows())
    hotter = int((table["lst_farki"] > 0).sum())
    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sıcakta durağa erişim: {len(table)} şehir</title>
<style>
  body {{ font: 16px/1.55 system-ui, sans-serif; background: #1a1a1a; color: #eee; margin: 0; padding: 32px 20px; }}
  main {{ max-width: 1000px; margin: 0 auto; }}
  h1 {{ font-size: 26px; line-height: 1.25; margin: 0 0 12px; }}
  h2 {{ font-size: 18px; margin: 28px 0 8px; }}
  p, li {{ max-width: 68ch; color: #ccc; }}
  a {{ color: #fdae6b; }}
  .tablo {{ overflow-x: auto; margin: 20px 0; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 14px; font-variant-numeric: tabular-nums; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid #3a3a3a; text-align: right; }}
  thead th {{ vertical-align: bottom; color: #bbb; font-weight: 600; min-width: 84px; }}
  th:first-child {{ text-align: left; position: sticky; left: 0; background: #1a1a1a; }}
</style>
</head>
<body>
<main>
<p><a href="../">Şehirler</a></p>
<h1>Sıcakta durağa kim uzak kalıyor?</h1>
<p>{len(table)} şehirde nüfusun, hafta içi 11:00-17:00 arasında saatte en az iki sefer alan en yakın durağa yürüme
mesafesi, sokak ağı üzerinden. Durağa uzak yaşayanların çevresi {hotter} şehirde yakın yaşayanlarınkinden daha sıcak,
{len(table) - hotter} şehirde değil.</p>
<div class="tablo" tabindex="0" role="region" aria-label="Şehir karşılaştırması">
<table>
<thead><tr>{head}</tr></thead>
<tbody>
{body}
</tbody>
</table>
</div>
<p><a href="karsilastirma.csv">Tabloyu CSV olarak indir</a></p>
<h2>Nasıl okunmalı</h2>
<ul>
<li><b>Uzak:</b> sık seferli durağa 400 m'den fazla yürüyenler. Metro ve tramvay durakları da sayılır.</li>
<li><b>Sıcakta:</b> şehir nüfusunun ortancasından yüksek yüzey sıcaklığında yaşayanlar.</li>
<li><b>Talebin yarısı için gölgelik:</b> tahmini durak talebinin yarısını 300 m yürüme içine almak için gereken sayı.
"Ulaşılamıyor", bütün aday duraklara gölgelik konsa bile yarının altında kalındığını gösterir.</li>
</ul>
<h2>Sınırlar</h2>
<ul>
<li>Dolmuş ve minibüs hiçbir tarifede yok, topluluk tarifelerinde bazı otobüs hatları da eksik olabilir. Gerçek
erişim bundan daha iyi olabilir.</li>
<li>Analiz alanı şehirden şehre değişir: İstanbul yalnızca Fatih ilçesidir, küçük şehirlerde yalnızca merkezdir.
Çevre mahalleleri içeren şehirlerde uzak nüfus daha yüksek çıkar.</li>
<li>Sıcaklık, uydunun ölçtüğü yüzey sıcaklığıdır, hava sıcaklığı değildir.</li>
<li>Nüfus, sayımın uydudan görülen binalara dağıtılmasıyla tahmin edilir. Haritada sanayi alanı olarak çizilmemiş iş
yerlerine nüfus düşebilir.</li>
</ul>
<p>Yöntem ve kod: <a href="{REPO_URL}">GitHub</a>. Tarife kaynakları her şehrin haritasında yazılıdır.
Harita verisi © OpenStreetMap katkıcıları.</p>
</main>
</body>
</html>
"""


def build(docs_dir: Path = DOCS_DIR) -> Path:
    table = load_rows(docs_dir)
    folder = docs_dir / PAGE
    folder.mkdir(parents=True, exist_ok=True)
    table.to_csv(folder / "karsilastirma.csv", index=False)
    with atomic_output_path(folder / "index.html") as temporary:
        temporary.write_text(render(table), encoding="utf-8")
    print(f"Kaydedildi: {folder / 'index.html'} ({len(table)} şehir)")
    return folder / "index.html"


if __name__ == "__main__":
    build()
