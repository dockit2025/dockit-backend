"""Tester för slimmade/delade prislistor (Ahlsell) och verktygen runt dem. Syntetisk data utom de sista testerna."""
import importlib.util
import json
from pathlib import Path

import pytest

from src.services import catalog_io, pricing

ROOT = Path(__file__).resolve().parents[1]

ROWS = [
    ["0000001", 215, "KABEL A", "QA0700", "M"],
    ["0000002", 12.5, "KABEL B ÅÄÖ", "QA0750", "M"],
    ["0000003K", 99, "KAMPANJ", "QA0100", "ST"],
    ["0000004", 1, "DOSA", "QH1601", "ST"],
]


def load_tool(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def write_slim(dirpath: Path, rows, per_part):
    dirpath.mkdir(parents=True, exist_ok=True)
    chunks = [rows[i:i + per_part] for i in range(0, len(rows), per_part)]
    for n, chunk in enumerate(chunks, start=1):
        data = {
            "format": catalog_io.SLIM_FORMAT, "wholesaler": "ahlsell", "part": n, "parts": len(chunks),
            "columns": catalog_io.AHLSELL_COLUMNS, "rows": chunk,
        }
        (dirpath / f"part-{n}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def as_dicts(rows):
    return [dict(zip(catalog_io.AHLSELL_COLUMNS, r)) for r in rows]


def test_parts_are_joined_in_order(tmp_path):
    write_slim(catalog_io.ahlsell_parts_dir(tmp_path), ROWS, per_part=3)
    got = catalog_io.load_ahlsell_rows(tmp_path)
    assert [r["artikelnummer"] for r in got] == ["0000001", "0000002", "0000003K", "0000004"]
    assert got[1] == {"artikelnummer": "0000002", "gn_pris": 12.5, "benamning": "KABEL B ÅÄÖ",
                      "materialklass": "QA0750", "enhet": "M"}
    assert catalog_io.ahlsell_available(tmp_path)


def test_legacy_single_file_fallback(tmp_path):
    (tmp_path / "price_catalog_ahlsell.json").write_text(json.dumps(as_dicts(ROWS)), encoding="utf-8")
    assert catalog_io.ahlsell_available(tmp_path)
    assert catalog_io.load_ahlsell_rows(tmp_path) == as_dicts(ROWS)


def test_parts_win_over_legacy_file(tmp_path):
    (tmp_path / "price_catalog_ahlsell.json").write_text(json.dumps(as_dicts(ROWS[:1])), encoding="utf-8")
    write_slim(catalog_io.ahlsell_parts_dir(tmp_path), ROWS, per_part=10)
    assert len(catalog_io.load_ahlsell_rows(tmp_path)) == 4


def test_nothing_available(tmp_path):
    assert not catalog_io.ahlsell_available(tmp_path)
    assert catalog_io.load_ahlsell_rows(tmp_path) == []


def test_missing_part_warns_but_returns_rest(tmp_path, capsys):
    d = catalog_io.ahlsell_parts_dir(tmp_path)
    write_slim(d, ROWS, per_part=2)
    (d / "part-2.json").unlink()
    got = catalog_io.load_ahlsell_rows(tmp_path)
    assert len(got) == 2
    assert "ofullständig" in capsys.readouterr().err


def test_incomplete_parts_fall_back_to_legacy_file(tmp_path, capsys):
    d = catalog_io.ahlsell_parts_dir(tmp_path)
    write_slim(d, ROWS, per_part=2)
    (d / "part-2.json").unlink()
    (tmp_path / "price_catalog_ahlsell.json").write_text(json.dumps(as_dicts(ROWS)), encoding="utf-8")
    assert catalog_io.load_ahlsell_rows(tmp_path) == as_dicts(ROWS)
    assert "ofullständig" in capsys.readouterr().err


def test_corrupt_part_is_reported_not_fatal(tmp_path, capsys):
    d = catalog_io.ahlsell_parts_dir(tmp_path)
    write_slim(d, ROWS, per_part=2)
    (d / "part-1.json").write_text("{trasig", encoding="utf-8")
    assert len(catalog_io.load_ahlsell_rows(tmp_path)) == 2
    assert "Kunde inte läsa part-1.json" in capsys.readouterr().err


def test_classic_and_slim_files_both_load(tmp_path):
    c = tmp_path / "classic.json"
    c.write_text(json.dumps(as_dicts(ROWS)), encoding="utf-8")
    s = tmp_path / "slim.json"
    s.write_text(json.dumps({"format": catalog_io.SLIM_FORMAT, "columns": catalog_io.AHLSELL_COLUMNS, "rows": ROWS}))
    assert catalog_io.load_catalog_file(c) == catalog_io.load_catalog_file(s)


def test_pricing_gives_same_prices_for_parts_and_legacy(tmp_path, monkeypatch):
    legacy, parts = tmp_path / "legacy", tmp_path / "parts"
    legacy.mkdir()
    parts.mkdir()
    (legacy / "price_catalog_ahlsell.json").write_text(json.dumps(as_dicts(ROWS)), encoding="utf-8")
    write_slim(catalog_io.ahlsell_parts_dir(parts), ROWS, per_part=2)

    def prices(catdir):
        monkeypatch.setattr(pricing, "PRICE_CATALOG_DIR", catdir)
        monkeypatch.setattr(pricing, "PRICE_CATALOG_AHLSELL", catdir / "price_catalog_ahlsell.json")
        monkeypatch.setattr(pricing, "PRICE_CATALOG_PRIMARY", catdir / "price_catalog.json")
        pricing._load_price_catalog.cache_clear()
        try:
            return dict(pricing._load_price_catalog())
        finally:
            pricing._load_price_catalog.cache_clear()

    a, b = prices(legacy), prices(parts)
    assert a == b == {"0000001": 215.0, "0000002": 12.5, "0000003K": 99.0, "0000004": 1.0}


def test_pricing_priority_ahlsell_before_primary_and_extras(tmp_path, monkeypatch):
    write_slim(catalog_io.ahlsell_parts_dir(tmp_path), [["0000001", 215, "A", "Q", "M"]], per_part=5)
    (tmp_path / "price_catalog.json").write_text(json.dumps(
        [{"artikelnummer": "0000001", "gn_pris": 1.0}, {"artikelnummer": "0000009", "gn_pris": 9.0}]))
    (tmp_path / "price_catalog_rexel.json").write_text(json.dumps(
        [{"artikelnummer": "0000009", "gn_pris": 8.0}, {"artikelnummer": "0000010", "gn_pris": 7.0}]))
    monkeypatch.setattr(pricing, "PRICE_CATALOG_DIR", tmp_path)
    monkeypatch.setattr(pricing, "PRICE_CATALOG_AHLSELL", tmp_path / "price_catalog_ahlsell.json")
    monkeypatch.setattr(pricing, "PRICE_CATALOG_PRIMARY", tmp_path / "price_catalog.json")
    pricing._load_price_catalog.cache_clear()
    try:
        assert pricing._load_price_catalog() == {"0000001": 215.0, "0000009": 9.0, "0000010": 7.0}
    finally:
        pricing._load_price_catalog.cache_clear()


# --- verktygen ----------------------------------------------------------------------

def test_split_parts_respects_max_bytes_and_roundtrips(tmp_path):
    tool = load_tool("ahlsell_excel_to_price_catalog")
    rows = [[f"{i:07d}", i % 7, f"BENÄMNING {i}", "QA0100", "ST"] for i in range(500)]
    d = catalog_io.ahlsell_parts_dir(tmp_path)
    files = tool.write_parts(rows, d, max_bytes=5000)
    assert len(files) > 3
    assert all(f.stat().st_size <= 5000 + 400 for f in files)  # + rubrikrad
    got = catalog_io.load_ahlsell_rows(tmp_path)
    assert [r["artikelnummer"] for r in got] == [r[0] for r in rows]
    assert got[10]["benamning"] == "BENÄMNING 10" and got[10]["gn_pris"] == 3.0


def test_rewrite_removes_stale_parts(tmp_path):
    tool = load_tool("ahlsell_excel_to_price_catalog")
    d = catalog_io.ahlsell_parts_dir(tmp_path)
    rows = [[f"{i:07d}", 1, "X", "Q", "M"] for i in range(200)]
    tool.write_parts(rows, d, max_bytes=2000)
    many = len(list(d.glob("part-*.json")))
    tool.write_parts(rows[:3], d, max_bytes=2000)
    assert many > 1 and len(list(d.glob("part-*.json"))) == 1


def test_rexel_tool_keeps_only_articles_missing_elsewhere(tmp_path):
    tool = load_tool("build_rexel_missing_catalog")
    write_slim(catalog_io.ahlsell_parts_dir(tmp_path), [["0000001", 5, "A", "Q", "M"]], per_part=5)
    (tmp_path / "price_catalog.json").write_text(json.dumps([{"artikelnummer": "0000002", "gn_pris": 2}]))
    gn = tmp_path / "gn.txt"
    gn.write_bytes((
        "Artikelnummer;Benämning;Enhet;Materialgrupp;GN-pris;Prisdatum;ALEM;Lagerförd;Status\r\n"
        "0000001;I AHLSELL;ST;11AAA;10,5;20261210;A;A;O\r\n"
        "0000002;I STOREL;ST;11AAA;20;20261210;A;A;O\r\n"
        "0000003;BARA REXEL KAPSKIVA _x001A_115;ST;22ÅÅÅ;30,25;20261210;A;A;O\r\n"
    ).encode("utf-8"))
    out = tmp_path / "out.json"
    assert tool.main(["--gn-txt", str(gn), "--catalog-dir", str(tmp_path), "--output", str(out)]) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data == [{"artikelnummer": "0000003", "benamning": "BARA REXEL KAPSKIVA \x1a115", "enhet": "ST",
                     "materialgrupp": "22ÅÅÅ", "gn_pris": 30.25}]


# --- de riktiga, incheckade listorna --------------------------------------------------

REAL = ROOT / "knowledge" / "catalogs"


@pytest.mark.skipif(not catalog_io.ahlsell_parts_dir(REAL).is_dir(), reason="slimmad Ahlsell-lista saknas")
def test_real_parts_are_small_and_complete():
    files = sorted(catalog_io.ahlsell_parts_dir(REAL).glob("part-*.json"))
    assert files and all(f.stat().st_size < 8 * 1024 * 1024 for f in files)
    first = json.loads(files[0].read_text(encoding="utf-8"))
    assert first["parts"] == len(files)
    rows = catalog_io.load_ahlsell_rows(REAL)
    assert len(rows) == 149_810
    by = {r["artikelnummer"]: r for r in rows}
    assert by["1820302"]["gn_pris"] == 484.0
    assert by["1820302"]["materialklass"] == "QH1601" and by["1820302"]["enhet"] == "ST"


@pytest.mark.skipif(not catalog_io.ahlsell_parts_dir(REAL).is_dir(), reason="slimmad Ahlsell-lista saknas")
def test_real_ref_map_all_priced_and_rexel_slim_is_consistent():
    pricing._load_price_catalog.cache_clear()
    ref_map = json.loads((REAL / "material_ref_map.json").read_text(encoding="utf-8"))
    catalog = pricing._load_price_catalog()
    missing = [r for r, art in ref_map.items() if catalog.get(str(art).strip(), 0) <= 0]
    assert missing == []
    assert catalog["1820302"] == 484.0
    assert ref_map["EXQ-3G2.5"] == "0435930" and catalog["0435930"] == 109.0
    assert ref_map["EXQ-5G1.5"] == "0435950" and catalog["0435950"] == 117.0
    # Rexel-listan ska bara ha artiklar som saknas hos Ahlsell och Storel
    ahl = {r["artikelnummer"] for r in catalog_io.load_ahlsell_rows(REAL)}
    sto = {str(r.get("artikelnummer")) for r in catalog_io.load_catalog_file(REAL / "price_catalog.json")}
    rex = catalog_io.load_catalog_file(REAL / "price_catalog_rexel.json")
    assert rex and not any(r["artikelnummer"] in ahl or r["artikelnummer"] in sto for r in rex)
