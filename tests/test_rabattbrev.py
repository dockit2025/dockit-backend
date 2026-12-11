"""Tester för rabattbrev-import och nettopris. Använder bara syntetiska filer."""
import json
from pathlib import Path

import pytest

from src.services import pricing, rabattbrev, rexel_gn

# --- syntetiska fixtures (påhittade grupper, artiklar och priser) -------------

GROUPS_LATIN1 = "11AAA;500;\r\n11BBB;795;\r\n\r\n22ÅÅÅ;250;\r\n33CCC;1000;\r\n44DDD;0;"
ITEMS = "0100002;900;\r\n200003;100;\r\n"

GN = (
    "Artikelnummer;Benämning;Enhet;Materialgrupp;GN-pris;Prisdatum;ALEM ansvarskod;Lagerförd;Status\r\n"
    "0100001;TESTARTIKEL A;ST;11AAA;100,00;20261210;A;A;O\r\n"
    "0100002;TESTARTIKEL B (artikelrabatt);ST;11AAA;100,00;20261210;A;A;O\r\n"
    "0100003;TESTARTIKEL C;M;11BBB;544,00;20261210;A;A;O\r\n"
    "0100004;TESTARTIKEL D (grupp saknas i brev);ST;99ZZZ;80,00;20261210;A;A;O\r\n"
    "0100005;TESTARTIKEL E (Å-grupp);ST;22ÅÅÅ;10,00;20261210;A;A;O\r\n"
    "0100006;TESTARTIKEL F (avrundning);ST;11AAA;33,33;20261210;A;A;O\r\n"
    "0100007;TESTARTIKEL G (halvt öre);ST;11BBB;0,10;20261210;A;A;O\r\n"
    "0100008;TESTARTIKEL H (100 %);ST;33CCC;50,00;20261210;A;A;O\r\n"
    "0100009;TESTARTIKEL I (0 % i brev);ST;44DDD;50,00;20261210;A;A;O\r\n"
)


@pytest.fixture()
def files(tmp_path: Path):
    g = tmp_path / "letter.txt"
    g.write_bytes(GROUPS_LATIN1.encode("latin-1"))
    i = tmp_path / "letter_ItemDiscount.txt"
    i.write_bytes(ITEMS.encode("ascii"))
    gn = tmp_path / "Rexel_GN_test.txt"
    gn.write_bytes(GN.encode("utf-8"))
    return g, i, gn


@pytest.fixture()
def env(tmp_path, files, monkeypatch):
    """Pekar pricing/rexel_gn mot syntetiska filer och en tom kundkatalog."""
    g, i, gn = files
    customers = tmp_path / "customers"
    monkeypatch.setattr(pricing, "CUSTOMERS_DIR", customers)
    monkeypatch.setenv("DOCKIT_REXEL_GN_PATH", str(gn))
    rexel_gn._CACHE.clear()
    rabattbrev._PROFILE_CACHE.clear()
    monkeypatch.setattr(pricing, "_load_material_ref_map", lambda: {})
    monkeypatch.setattr(pricing, "get_favorite_article", lambda c, r: None)
    profile = rabattbrev.build_profile(g, i)
    rabattbrev.save_profile("hantverkare1", profile, base_dir=customers)
    return customers


# --- parser -------------------------------------------------------------------

def test_tenths_of_percent_parsing():
    parsed, warnings = rabattbrev.parse_discount_lines("AAA;795;\nBBB;5;\nCCC;1000;\nDDD;0;")
    assert parsed == {"AAA": 79.5, "BBB": 0.5, "CCC": 100.0, "DDD": 0.0}
    assert warnings == []


def test_latin1_decoding_and_a_ring_group(files):
    g, _, _ = files
    # filen är latin-1 och inte giltig UTF-8
    with pytest.raises(UnicodeDecodeError):
        g.read_bytes().decode("utf-8")
    groups, warnings = rabattbrev.parse_group_discounts(g)
    assert groups["22ÅÅÅ"] == 25.0
    assert set(groups) == {"11AAA", "11BBB", "22ÅÅÅ", "33CCC", "44DDD"}
    assert warnings == []


def test_utf8_with_bom_also_decodes(tmp_path):
    f = tmp_path / "u.txt"
    f.write_bytes(b"\xef\xbb\xbf" + "18SCÅ;795;\r\n".encode("utf-8"))
    groups, _ = rabattbrev.parse_group_discounts(f)
    assert groups == {"18SCÅ": 79.5}


def test_crlf_blank_lines_and_missing_trailing_semicolon():
    parsed, warnings = rabattbrev.parse_discount_lines("A;100\r\n\r\n  \r\nB;200;\r\n")
    assert parsed == {"A": 10.0, "B": 20.0}
    assert warnings == []


def test_bad_lines_are_skipped_with_warnings():
    parsed, warnings = rabattbrev.parse_discount_lines("OK;100;\nJUNK\n;50;\nX;abc;\nY;-5;\nZ;1001;\n")
    assert parsed == {"OK": 10.0}
    assert len(warnings) == 5
    assert all("rad" in w for w in warnings)


def test_duplicate_last_wins_with_warning():
    parsed, warnings = rabattbrev.parse_discount_lines("A;100;\nA;200;\n")
    assert parsed == {"A": 20.0}
    assert len(warnings) == 1


def test_leading_zeros_in_article_numbers(files):
    _, i, _ = files
    items, _ = rabattbrev.parse_item_discounts(i)
    # "200003" (utan nolla) och "0100002" normaliseras till sjusiffriga nummer
    assert items == {"0100002": 90.0, "0200003": 10.0}
    assert rabattbrev.normalize_article("436801") == rabattbrev.normalize_article("0436801") == "0436801"
    assert rabattbrev.normalize_article("00436801") == "0436801"


def test_profile_shape_and_no_paths(files):
    g, i, _ = files
    p = rabattbrev.build_profile(g, i)
    assert p["wholesaler"] == "rexel"
    assert p["group_discounts"]["11BBB"] == 79.5
    assert p["item_discounts"]["0100002"] == 90.0
    assert p["source_file"] == "letter.txt"  # bara filnamn
    assert p["item_source_file"] == "letter_ItemDiscount.txt"
    assert p["imported_at"]


def test_unsupported_wholesaler_and_unsafe_id(files, tmp_path):
    g, _, _ = files
    with pytest.raises(ValueError):
        rabattbrev.build_profile(g, wholesaler="ahlsell")
    for bad in ["", "../x", "a/b", "..", ".hidden"]:
        with pytest.raises(ValueError):
            rabattbrev.profile_path(bad, base_dir=tmp_path)


def test_save_and_load_roundtrip(files, tmp_path):
    g, i, _ = files
    path = rabattbrev.save_profile("c1", rabattbrev.build_profile(g, i), base_dir=tmp_path)
    assert path == tmp_path / "c1" / "discounts_rexel.json"
    loaded = rabattbrev.load_profile("c1", base_dir=tmp_path)
    assert loaded["group_discounts"]["22ÅÅÅ"] == 25.0
    assert rabattbrev.load_profile("finns-inte", base_dir=tmp_path) is None
    assert rabattbrev.load_profile(None, base_dir=tmp_path) is None


# --- nettoberäkning -----------------------------------------------------------

def test_rounding_to_two_decimals():
    assert rabattbrev.compute_net(544, 79.5) == 111.52
    assert rabattbrev.compute_net("33.33", 50.0) == 16.67   # 16.665 -> halva uppåt
    assert rabattbrev.compute_net("0.10", 79.5) == 0.02     # 0.0205 -> 0.02
    assert rabattbrev.compute_net(100, 0) == 100.0
    assert rabattbrev.compute_net(100, 100) == 0.0


def test_item_beats_group(env):
    b = pricing.get_price_breakdown("hantverkare1", "0100002")
    assert b["discount_source"] == "item"
    assert b["discount_pct"] == 90.0          # inte grupp 11AAA = 50 %
    assert b["gross"] == 100.0 and b["net"] == 10.0


def test_group_applied(env):
    b = pricing.get_price_breakdown("hantverkare1", "0100003")
    assert b["materialgrupp"] == "11BBB"
    assert b["discount_source"] == "group"
    assert b["discount_pct"] == 79.5
    assert b["gross"] == 544.0 and b["net"] == 111.52
    assert b["wholesaler"] == "rexel" and b["article_number"] == "0100003"


def test_missing_group_gives_zero_discount(env):
    b = pricing.get_price_breakdown("hantverkare1", "0100004")
    assert b["materialgrupp"] == "99ZZZ"
    assert b["discount_source"] == "none"
    assert b["discount_pct"] == 0.0
    assert b["net"] == b["gross"] == 80.0


def test_a_ring_group_name(env):
    b = pricing.get_price_breakdown("hantverkare1", "0100005")
    assert b["materialgrupp"] == "22ÅÅÅ"
    assert b["discount_pct"] == 25.0 and b["net"] == 7.5


def test_leading_zero_variants_of_article_ref(env):
    a = pricing.get_price_breakdown("hantverkare1", "100003")
    b = pricing.get_price_breakdown("hantverkare1", "0100003")
    assert a["net"] == b["net"] == 111.52
    assert a["article_number"] == "0100003"


def test_rounding_in_breakdown(env):
    assert pricing.get_price_breakdown("hantverkare1", "0100006")["net"] == 16.67
    assert pricing.get_price_breakdown("hantverkare1", "0100007")["net"] == 0.02


def test_full_and_zero_discount(env):
    assert pricing.get_price_breakdown("hantverkare1", "0100008")["net"] == 0.0
    z = pricing.get_price_breakdown("hantverkare1", "0100009")
    assert z["discount_source"] == "group" and z["discount_pct"] == 0.0 and z["net"] == 50.0


def test_no_profile_means_net_equals_gross(env):
    for cid in (None, "", "okand"):
        b = pricing.get_price_breakdown(cid, "0100003")
        assert b["has_profile"] is False
        assert b["discount_source"] == "none" and b["net"] == b["gross"] == 544.0


def test_unknown_article(env):
    b = pricing.get_price_breakdown("hantverkare1", "9999999")
    assert b["found"] is False and b["gross"] == 0.0 and b["net"] == 0.0


def test_unsupported_wholesaler_in_breakdown(env):
    with pytest.raises(ValueError):
        pricing.get_price_breakdown("hantverkare1", "0100003", wholesaler="ahlsell")


def test_no_markup_means_price_equals_net(env):
    b = pricing.get_price_breakdown("hantverkare1", "0100003")
    assert b["price"] == b["net"] == 111.52
    assert pricing.get_price_breakdown("hantverkare1", "0100003", markup_pct=25)["price"] == 139.4


def test_get_price_unchanged_by_discount_profile(env, monkeypatch):
    """get_price ska inte påverkas av rabattprofiler (bruttopris som tidigare)."""
    monkeypatch.setattr(pricing, "_load_price_catalog", lambda: {"0100003": 544.0})
    monkeypatch.setattr(pricing, "_load_customer_price_list", lambda c: {})
    assert pricing.get_price("hantverkare1", "0100003") == 544.0


# --- GN-läsning ---------------------------------------------------------------

def test_gn_parse_skips_header_and_reads_decimal_comma(files):
    _, _, gn = files
    rows = rexel_gn.load_gn_txt(gn)
    assert len(rows) == 9
    assert rows["0100003"]["gross"] == 544 and rows["0100005"]["materialgrupp"] == "22ÅÅÅ"
    assert str(rows["0100006"]["gross"]) == "33.33"


def test_gn_json_fallback(tmp_path):
    f = tmp_path / "price_catalog_rexel.json"
    f.write_text(json.dumps([{"artikelnummer": "0100010", "materialgrupp": "11AAA", "gn_pris": 12.5}]))
    assert rexel_gn.load_gn_json(f)["0100010"]["gross"] == 12.5


# --- CLI ----------------------------------------------------------------------

def test_cli_import(files, tmp_path, capsys):
    import importlib.util
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("import_rabattbrev", root / "scripts" / "import_rabattbrev.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    g, _, _ = files
    out = tmp_path / "cust"
    rc = mod.main(["--craftsman", "cli1", "--group-file", str(g), "--base-dir", str(out)])
    assert rc == 0
    prof = json.loads((out / "cli1" / "discounts_rexel.json").read_text(encoding="utf-8"))
    assert prof["item_discounts"]["0100002"] == 90.0   # hittade syskonfilen _ItemDiscount
    printed = capsys.readouterr().out
    assert "79.5" not in printed  # inga rabattvärden i utskriften
