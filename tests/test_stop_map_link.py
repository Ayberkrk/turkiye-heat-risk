import build_docs_index
from core import map_builder


def _page(docs, city, stop_map):
    (docs / city).mkdir(parents=True)
    (docs / city / "index.html").write_text(
        "<div><a href='x'>&#8681; Verileri indir (Excel, CSV, görseller)</a>\n</div>", encoding="utf-8")
    if stop_map:
        (docs / city / "duraklar").mkdir()
        (docs / city / "duraklar" / "index.html").write_text("harita", encoding="utf-8")


def test_city_page_gets_one_link_however_often_it_is_added(monkeypatch, tmp_path):
    monkeypatch.setattr(map_builder, "DOCS_DIR", tmp_path)
    _page(tmp_path, "konya", stop_map=True)
    assert map_builder.add_stop_map_link("konya")
    assert not map_builder.add_stop_map_link("konya")
    html = (tmp_path / "konya" / "index.html").read_text(encoding="utf-8")
    assert html.count("/konya/duraklar/'") == 1


def test_city_without_stop_map_is_left_alone(monkeypatch, tmp_path):
    monkeypatch.setattr(map_builder, "DOCS_DIR", tmp_path)
    _page(tmp_path, "sinop", stop_map=False)
    assert map_builder.stop_map_link("sinop") == ""
    assert not map_builder.add_stop_map_link("sinop")


def test_index_links_only_cities_with_a_stop_map(monkeypatch, tmp_path):
    monkeypatch.setattr(build_docs_index, "DOCS_DIR", tmp_path)
    _page(tmp_path, "konya", stop_map=True)
    _page(tmp_path, "sinop", stop_map=False)
    cities = [{"city_id": c, "name": c.title(), "years": ["2026"], "road_count": 1, "avg_hvi_percentage": 50.0,
               "top_risk_mahalle": None, "formula_version": None} for c in ("konya", "sinop")]
    assert "./konya/duraklar/" in build_docs_index._city_card(cities[0])
    assert "duraklar" not in build_docs_index._city_card(cities[1])
    note = build_docs_index._stop_map_note(cities)
    assert "1 şehir" in note and "sinop" not in note
    assert build_docs_index._stop_map_note(cities[1:]) == ""
