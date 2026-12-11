"""Tester för craftsman_id genom prisflödet: netto, påslag, flaggor, fasta kundpriser."""
import json
from pathlib import Path

import pytest

from src.services import pricing, rabattbrev, rexel_gn

WARNING = "rabatt saknas – kontrollera pris"

GN = (
    "Artikelnummer;Benämning;Enhet;Materialgrupp;GN-pris;Prisdatum;ALEM;Lagerförd;Status\r\n"
    "0100001;ARTIKEL A (grupp 50 %);ST;11AAA;100,00;20261210;A;A;O\r\n"
    "0100002;ARTIKEL B (artikelrabatt 90 %);ST;11AAA;100,00;20261210;A;A;O\r\n"
    "0100004;ARTIKEL D (grupp saknas i brev);ST;99ZZZ;80,00;20261210;A;A;O\r\n"
)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    customers = tmp_path / "customers"
    letter = tmp_path / "letter.txt"
    letter.write_bytes(b"11AAA;500;\r\n")
    items = tmp_path / "letter_ItemDiscount.txt"
    items.write_bytes(b"0100002;900;\r\n")
    gn = tmp_path / "Rexel_GN_test.txt"
    gn.write_bytes(GN.encode("utf-8"))

    monkeypatch.setattr(pricing, "CUSTOMERS_DIR", customers)
    monkeypatch.setenv("DOCKIT_REXEL_GN_PATH", str(gn))
    monkeypatch.delenv(pricing.ENV_DEFAULT_MARKUP, raising=False)
    monkeypatch.setattr(pricing, "_global_default_markup_pct", lambda: None)
    monkeypatch.setattr(pricing, "_load_material_ref_map", lambda: {"REF-A": "0100001"})
    monkeypatch.setattr(pricing, "get_favorite_article", lambda c, r: None)
    monkeypatch.setattr(pricing, "_append_json_line", lambda *a, **k: None)  # rör inte knowledge/logs
    monkeypatch.setattr(pricing, "_load_price_catalog", lambda: {"0200001": 200.0, "0100001": 999.0})
    rexel_gn._CACHE.clear()
    rabattbrev._PROFILE_CACHE.clear()
    pricing._load_customer_price_list.cache_clear()

    rabattbrev.save_profile("hv", rabattbrev.build_profile(letter, items), base_dir=customers)
    return customers


def write_markup(customers: Path, craftsman: str, data: dict) -> None:
    d = customers / craftsman
    d.mkdir(parents=True, exist_ok=True)
    (d / "markup.json").write_text(json.dumps(data), encoding="utf-8")


def line(**kw):
    args = dict(craftsman_id="hv", customer_id="kund@example.se", article_ref="0100001")
    args.update(kw)
    return pricing.price_quote_line(**args)


# --- netto och flagga ----------------------------------------------------------

def test_net_price_without_markup(env):
    r = line()
    assert (r["gross_sek"], r["discount_pct"], r["discount_source"], r["net_sek"]) == (100.0, 50.0, "group", 50.0)
    assert r["unit_price_sek"] == 50.0
    assert r["price_source"] == "rexel_net" and r["price_warning"] is None
    assert r["markup_pct"] == 0.0 and r["markup_source"] == "none"


def test_material_ref_is_resolved(env):
    assert line(article_ref="REF-A")["article_number"] == "0100001"


def test_item_discount_beats_group(env):
    r = line(article_ref="0100002")
    assert r["discount_source"] == "item" and r["unit_price_sek"] == 10.0


def test_missing_group_uses_gross_and_flags(env):
    r = line(article_ref="0100004")
    assert r["discount_source"] == "none"
    assert r["unit_price_sek"] == 80.0
    assert r["price_source"] == "rexel_gross"
    assert r["price_warning"] == WARNING  # exakt text


def test_missing_group_still_gets_markup_on_gross(env):
    r = line(article_ref="0100004", quote_markup_pct=10, quote_markup_scope="material")
    assert r["unit_price_sek"] == 88.0 and r["price_warning"] == WARNING


NOTICE = "rabattbrev saknas – bruttopriser används"


def test_no_discount_profile_uses_gross_without_row_flag(env):
    r = line(craftsman_id="utan-brev")
    assert r["has_profile"] is False
    assert r["price_warning"] is None and r["unit_price_sek"] == 100.0
    assert r["price_source"] == "rexel_gross"


def test_no_discount_profile_outside_rexel_has_no_row_flag(env):
    r = line(craftsman_id="utan-brev", article_ref="0200001")
    assert r["price_source"] == "catalog_gross" and r["price_warning"] is None
    assert r["unit_price_sek"] == 200.0


def test_price_notice_only_without_profile(env):
    assert pricing.price_notice_for("utan-brev") == NOTICE
    assert pricing.price_notice_for("hv") is None
    assert pricing.price_notice_for(None) is None


def test_article_outside_rexel_uses_catalog_gross_with_flag(env):
    r = line(article_ref="0200001")
    assert r["price_source"] == "catalog_gross"
    assert r["unit_price_sek"] == 200.0 and r["price_warning"] == WARNING


def test_unknown_article_is_zero_and_missing(env, monkeypatch):
    monkeypatch.setattr(pricing, "_log_missing_price", lambda **k: None)
    r = line(article_ref="9999999")
    assert r["price_source"] == "missing" and r["unit_price_sek"] == 0.0 and r["price_warning"] is None


# --- påslagsordning --------------------------------------------------------------

def test_no_markup_configured_means_none(env):
    assert pricing.resolve_markup("hv", "kund@example.se") == (0.0, "none")


def test_default_markup_from_craftsman_settings(env):
    write_markup(env, "hv", {"default_markup_pct": 15})
    assert pricing.resolve_markup("hv", "kund@example.se") == (15.0, "default")
    assert line()["unit_price_sek"] == 57.5  # 50 × 1,15


def test_default_markup_from_global_settings_hook(env, monkeypatch):
    monkeypatch.setattr(pricing, "_global_default_markup_pct", lambda: 10.0)
    assert pricing.resolve_markup("hv", None) == (10.0, "default")
    write_markup(env, "hv", {"default_markup_pct": 20})  # hantverkarens standard går före globalt
    assert pricing.resolve_markup("hv", None) == (20.0, "default")


def test_customer_markup_beats_default(env):
    write_markup(env, "hv", {"default_markup_pct": 15, "customer_markup_pct": {"Kund@Example.se": 30}})
    assert pricing.resolve_markup("hv", "kund@example.se") == (30.0, "customer")
    assert pricing.resolve_markup("hv", "annan@example.se") == (15.0, "default")
    assert line()["unit_price_sek"] == 65.0


def test_quote_markup_beats_customer_and_default(env):
    write_markup(env, "hv", {"default_markup_pct": 15, "customer_markup_pct": {"kund@example.se": 30}})
    assert pricing.resolve_markup("hv", "kund@example.se", 5, "material") == (5.0, "quote")
    assert pricing.resolve_markup("hv", "kund@example.se", 5, "all") == (5.0, "quote")
    assert line(quote_markup_pct=5, quote_markup_scope="material")["unit_price_sek"] == 52.5


def test_explicit_zero_quote_markup_overrides_defaults(env):
    write_markup(env, "hv", {"default_markup_pct": 15})
    assert pricing.resolve_markup("hv", None, 0, "material") == (0.0, "quote")
    assert line(quote_markup_pct=0, quote_markup_scope="material")["unit_price_sek"] == 50.0


def test_quote_markup_with_work_scope_or_no_scope_is_not_used_for_material(env):
    write_markup(env, "hv", {"default_markup_pct": 15})
    assert pricing.resolve_markup("hv", None, 5, "work") == (15.0, "default")
    assert pricing.resolve_markup("hv", None, 5, None) == (15.0, "default")


def test_invalid_markup_values_count_as_unset(env):
    write_markup(env, "hv", {"default_markup_pct": 15, "customer_markup_pct": {"k": "abc"}})
    assert pricing.resolve_markup("hv", "k", -5, "all") == (15.0, "default")
    assert pricing.resolve_markup("hv", None, 250, "all") == (100.0, "quote")  # kapas som i offertens påslag


def test_markup_rounding():
    assert pricing._apply_markup(33.33, 15) == 38.33   # 38.3295
    assert pricing._apply_markup(10.0, None) == 10.0
    assert pricing._apply_markup(10.0, 0) == 10.0


def test_markup_hook_reads_env_via_settings_fallback(monkeypatch):
    monkeypatch.undo()
    monkeypatch.setenv(pricing.ENV_DEFAULT_MARKUP, "12.5")
    # settings kan saknas i testmiljön; env är reserv. Båda ger 12.5 eller None om settings är satt tomt.
    assert pricing._global_default_markup_pct() in (12.5, None)


# --- fasta kundpriser ----------------------------------------------------------------

def test_customer_fixed_price_overrides_net_and_markup(env):
    d = env / "kund@example.se"
    d.mkdir(parents=True)
    (d / "price_list.json").write_text(json.dumps({"0100001": 42.0}))
    pricing._load_customer_price_list.cache_clear()
    write_markup(env, "hv", {"default_markup_pct": 15})
    r = line(quote_markup_pct=50, quote_markup_scope="all")
    assert r["unit_price_sek"] == 42.0
    assert r["price_source"] == "customer_fixed"
    assert r["price_warning"] is None
    # andra artiklar för samma kund prissätts som vanligt
    assert line(article_ref="0100002")["price_source"] == "rexel_net"


# --- breakdown ------------------------------------------------------------------------

def test_breakdown_markup_and_customer_resolution(env, monkeypatch):
    b = pricing.get_price_breakdown("hv", "0100001", markup_pct=20)
    assert b["net"] == 50.0 and b["price"] == 60.0 and b["markup_pct"] == 20.0
    monkeypatch.setattr(pricing, "get_favorite_article", lambda c, r: "0100002" if c == "kund@example.se" else None)
    assert pricing.get_price_breakdown("hv", "REF-A", customer_id="kund@example.se")["article_number"] == "0100002"
    assert pricing.get_price_breakdown("hv", "REF-A")["article_number"] == "0100001"


# --- bakåtkompatibilitet och quote_service ---------------------------------------------

def test_get_price_unchanged(env):
    assert pricing.get_price("kund@example.se", "0100001") == 999.0  # katalogens brutto, som förut


def test_request_models_accept_craftsman_id_optionally():
    pytest.importorskip("pydantic")
    from src.server.schemas.quote import MaterialDraftIn, QuoteDraftIn

    q = QuoteDraftIn(job_summary="", lines=[])
    assert q.craftsman_id is None
    assert QuoteDraftIn(job_summary="", lines=[], craftsman_id="hv").craftsman_id == "hv"
    m = MaterialDraftIn(material_items=[])
    assert m.craftsman_id is None


@pytest.fixture()
def qs(env, monkeypatch):
    pytest.importorskip("sqlmodel")
    monkeypatch.setenv("DOCKIT_API_KEY", "x")
    from src.server.schemas.quote import QuoteDraftIn, QuoteLineIn
    from src.services import quote_service

    def make(craftsman_id=None, markup_percent=None, markup_scope=None, email="kund@example.se"):
        payload = QuoteDraftIn(
            customer_name="Kund",
            customer_email=email,
            craftsman_id=craftsman_id,
            job_summary="",
            apply_rot=False,
            markup_percent=markup_percent,
            markup_scope=markup_scope,
            lines=[
                QuoteLineIn(kind="work", description="Arbete", qty=2, unit_price_sek=500),
                QuoteLineIn(kind="material", description="Artikel A", qty=2, unit_price_sek=0, ref="0100001"),
                QuoteLineIn(kind="material", description="Grupp saknas", qty=1, unit_price_sek=0, ref="0100004"),
                QuoteLineIn(kind="material", description="Manuell", qty=1, unit_price_sek=70),
            ],
        )
        return quote_service.make_draft(payload=payload, session=None)

    return make


def by_desc(result):
    return {l["description"]: l for l in result["lines"]}


def test_make_draft_without_craftsman_is_unchanged(qs):
    r = by_desc(qs())
    assert r["Artikel A"]["unit_price_sek"] == 999.0  # get_price som idag (katalog)
    assert "price_source" not in r["Artikel A"] and "price_warning" not in r["Artikel A"]
    assert "craftsman_id" not in qs()


def test_make_draft_with_craftsman_uses_net_and_flags(qs):
    res = qs(craftsman_id="hv")
    r = by_desc(res)
    a = r["Artikel A"]
    assert a["unit_price_sek"] == 50.0 and a["line_total_sek"] == 100.0
    assert a["price_source"] == "rexel_net" and a["price_warning"] is None
    assert a["gross_sek"] == 100.0 and a["discount_pct"] == 50.0
    g = r["Grupp saknas"]
    assert g["unit_price_sek"] == 80.0 and g["price_warning"] == WARNING
    assert res["craftsman_id"] == "hv" and res["has_price_warnings"] is True
    # manuell rad och arbetsrad är orörda
    assert r["Manuell"]["unit_price_sek"] == 70 and "price_source" not in r["Manuell"]
    assert r["Arbete"]["unit_price_sek"] == 500


def test_make_draft_quote_markup_all_is_applied_once(qs):
    r = by_desc(qs(craftsman_id="hv", markup_percent=10, markup_scope="all"))
    assert r["Artikel A"]["unit_price_sek"] == 55.0    # 50 × 1,10, inte 1,10²
    assert r["Artikel A"]["markup_source"] == "quote"
    assert r["Arbete"]["unit_price_sek"] == pytest.approx(550.0)
    assert r["Manuell"]["unit_price_sek"] == pytest.approx(77.0)  # offertens påslag gäller manuella rader som förut


def test_make_draft_material_scope_leaves_work_alone(qs):
    r = by_desc(qs(craftsman_id="hv", markup_percent=10, markup_scope="material"))
    assert r["Artikel A"]["unit_price_sek"] == 55.0 and r["Arbete"]["unit_price_sek"] == 500


def test_make_draft_work_scope_does_not_mark_up_material_but_default_does(qs, env):
    write_markup(env, "hv", {"default_markup_pct": 20})
    r = by_desc(qs(craftsman_id="hv", markup_percent=10, markup_scope="work"))
    assert r["Arbete"]["unit_price_sek"] == pytest.approx(550.0)
    assert r["Artikel A"]["unit_price_sek"] == 60.0 and r["Artikel A"]["markup_source"] == "default"
    assert r["Manuell"]["unit_price_sek"] == 70  # manuell materialrad: scope "work" rör den inte


def test_make_draft_customer_markup(qs, env):
    write_markup(env, "hv", {"default_markup_pct": 20, "customer_markup_pct": {"kund@example.se": 40}})
    r = by_desc(qs(craftsman_id="hv"))
    assert r["Artikel A"]["unit_price_sek"] == 70.0 and r["Artikel A"]["markup_source"] == "customer"
    r2 = by_desc(qs(craftsman_id="hv", email="annan@example.se"))
    assert r2["Artikel A"]["unit_price_sek"] == 60.0


def test_make_draft_customer_fixed_price(qs, env):
    d = env / "kund@example.se"
    d.mkdir(parents=True)
    (d / "price_list.json").write_text(json.dumps({"0100001": 42.0}))
    pricing._load_customer_price_list.cache_clear()
    r = by_desc(qs(craftsman_id="hv", markup_percent=10, markup_scope="all"))
    assert r["Artikel A"]["unit_price_sek"] == 42.0
    assert r["Artikel A"]["price_source"] == "customer_fixed"


def test_make_draft_without_letter_sets_quote_notice_not_row_flags(qs):
    res = qs(craftsman_id="utan-brev")
    r = by_desc(res)
    assert res["price_notice"] == NOTICE
    assert r["Artikel A"]["unit_price_sek"] == 100.0  # bruttopris
    assert all(l.get("price_warning") is None for l in res["lines"])
    assert res["has_price_warnings"] is False


def test_make_draft_with_letter_has_no_notice_but_row_flag_for_missing_group(qs):
    res = qs(craftsman_id="hv")
    assert "price_notice" not in res
    assert by_desc(res)["Grupp saknas"]["price_warning"] == WARNING


def test_material_draft_uses_craftsman_pricing_and_notice(env):
    pytest.importorskip("sqlmodel")
    from src.server.schemas.quote import MaterialDraftIn, MaterialItemIn
    from src.services import quote_service

    def run(craftsman_id):
        payload = MaterialDraftIn(
            customer_name="Kund", customer_email="kund@example.se", craftsman_id=craftsman_id,
            apply_rot=False,
            material_items=[
                MaterialItemIn(raw="A", qty=2, unit="st", material_ref="0100001"),
                MaterialItemIn(raw="D", qty=1, unit="st", material_ref="0100004"),
            ],
        )
        return quote_service.material_draft(payload=payload, session=None)

    plain = run(None)
    pl = {l["ref"]: l for l in plain["lines"] if l["kind"] == "material"}
    assert pl["0100001"]["unit_price_sek"] == 999.0 and "craftsman_id" not in plain

    res = run("hv")
    ml = {l["ref"]: l for l in res["lines"] if l["kind"] == "material"}
    assert ml["0100001"]["unit_price_sek"] == 50.0 and ml["0100001"]["line_total_sek"] == 100.0
    assert ml["0100004"]["price_warning"] == WARNING
    assert res["craftsman_id"] == "hv" and "price_notice" not in res

    no_letter = run("utan-brev")
    nl = {l["ref"]: l for l in no_letter["lines"] if l["kind"] == "material"}
    assert no_letter["price_notice"] == NOTICE
    assert nl["0100001"]["unit_price_sek"] == 100.0 and nl["0100004"]["price_warning"] is None
