import json

import pytest

import build_docs_index
import build_stop_comparison as comparison


def _city(docs, city, name, far, half, access=True, official=True):
    folder = docs / city / "duraklar"
    folder.mkdir(parents=True)
    summary = {"sehir": name, "golgelik_sayisi": 5, "kapsanan_talep_payi": 0.2, "resmi_tarife": official,
               "getiri": {"talebin_yarisi_icin": half}}
    if access:
        summary["erisim"] = {"ortanca_yurume_m": 250, "uzak_nufus_payi": {"400": far}, "uzak_ve_sicak_nufus_payi": far / 2,
                             "lst_farki_uzak_yakin": -0.4}
    (folder / "ozet.json").write_text(json.dumps(summary), encoding="utf-8")


def test_page_orders_by_far_share_and_skips_cities_without_access(tmp_path):
    _city(tmp_path, "a", "A<b>", 0.1, 40)
    _city(tmp_path, "b", "Bursa", 0.6, None, official=False)
    _city(tmp_path, "c", "Tramvaylı", 0.9, 3, access=False)
    page = comparison.build(tmp_path).read_text(encoding="utf-8")
    assert page.index("Bursa") < page.index("A&lt;b&gt;")
    assert "Tramvaylı" not in page
    assert "<td>%60</td>" in page and "<td>-0,4</td>" in page
    assert page.count("<td>ulaşılamıyor</td>") == 1
    table = (tmp_path / comparison.PAGE / "karsilastirma.csv").read_text(encoding="utf-8").splitlines()
    assert table[1].startswith("b,Bursa,250,0.6")
    assert table[2].split(",")[8] == "40"


def test_no_measured_city_is_an_error(tmp_path):
    with pytest.raises(SystemExit):
        comparison.build(tmp_path)


def test_home_page_links_the_comparison_only_when_it_exists(monkeypatch, tmp_path):
    monkeypatch.setattr(build_docs_index, "DOCS_DIR", tmp_path)
    (tmp_path / "a" / "duraklar").mkdir(parents=True)
    (tmp_path / "a" / "duraklar" / "index.html").write_text("x")
    cities = [{"city_id": "a", "name": "A"}]
    assert comparison.PAGE not in build_docs_index._stop_map_note(cities)
    (tmp_path / comparison.PAGE).mkdir()
    (tmp_path / comparison.PAGE / "index.html").write_text("x")
    assert f'href="./{comparison.PAGE}/"' in build_docs_index._stop_map_note(cities)
