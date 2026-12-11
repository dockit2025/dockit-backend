"""Tester för småmaterialpaketet. Syntetiska inställningar."""
import json
from pathlib import Path

import pytest

from src.services import pricing, smamaterial


@pytest.fixture()
def customers(tmp_path, monkeypatch):
    d = tmp_path / "customers"
    monkeypatch.setattr(pricing, "CUSTOMERS_DIR", d)
    monkeypatch.setattr(pricing, "_global_default_markup_pct", lambda: None)
    monkeypatch.setattr(pricing, "_append_json_line", lambda *a, **k: None)
    pricing._load_customer_price_list.cache_clear()
    return d


def write_settings(customers: Path, craftsman: str, data: dict) -> None:
    p = customers / craftsman
    p.mkdir(parents=True, exist_ok=True)
    (p / "markup.json").write_text(json.dumps(data), encoding="utf-8")


# --- belopp och validering --------------------------------------------------------

@pytest.mark.parametrize("size,amount", [("small", 150.0), ("medium", 300.0), ("large", 500.0)])
def test_default_amounts_per_size(customers, size, amount):
    line, warn = smamaterial.build_package_line(size)
    assert warn is None
    assert line["qty"] == 1.0
    assert line["unit_price_sek"] == amount and line["line_total_sek"] == amount
    assert line["smamaterial_size"] == size and line["smamaterial_amount_sek"] == amount
    assert line["description"] == f"Småmaterial ({size})"
    assert line["price_source"] == "smamaterial_paket"
    assert line["kind"] == "material" and line["is_rot_eligible"] is False


def test_size_is_case_and_space_insensitive(customers):
    assert smamaterial.build_package_line(" Medium ")[0]["smamaterial_size"] == "medium"


@pytest.mark.parametrize("size", [None, "", "ingen", "none"])
def test_no_package(customers, size):
    assert smamaterial.build_package_line(size) == (None, None)


@pytest.mark.parametrize("size", ["xl", "stor", 3, "small medium"])
def test_invalid_size(customers, size):
    line, warn = smamaterial.build_package_line(size)
    assert line is None and warn == smamaterial.WARNING_INVALID_SIZE


def test_craftsman_override(customers):
    write_settings(customers, "hv", {"smamaterial_paket": {"small": 175, "large": 600}})
    assert smamaterial.get_package_amounts("hv") == {"small": 175.0, "medium": 300.0, "large": 600.0}
    assert smamaterial.build_package_line("small", "hv")[0]["unit_price_sek"] == 175.0
    assert smamaterial.build_package_line("medium", "hv")[0]["unit_price_sek"] == 300.0  # saknas -> standard
    # annan hantverkare påverkas inte
    assert smamaterial.get_package_amounts("annan") == smamaterial.DEFAULT_AMOUNTS


def test_invalid_override_falls_back_to_default(customers):
    write_settings(customers, "hv", {"smamaterial_paket": {"small": -5, "medium": "abc", "large": None}})
    assert smamaterial.get_package_amounts("hv") == smamaterial.DEFAULT_AMOUNTS


def test_override_zero_means_no_line(customers):
    write_settings(customers, "hv", {"smamaterial_paket": {"small": 0}})
    assert smamaterial.build_package_line("small", "hv") == (None, None)


# --- påslag -----------------------------------------------------------------------

def test_no_markup_on_package_by_default(customers):
    write_settings(customers, "hv", {"default_markup_pct": 20})
    line, _ = smamaterial.build_package_line("medium", "hv", quote_markup_pct=50, quote_markup_scope="all")
    assert line["unit_price_sek"] == 300.0 and line["markup_pct"] == 0.0


def test_markup_configurable(customers):
    write_settings(customers, "hv", {"default_markup_pct": 20, "smamaterial_paket": {"apply_markup": True}})
    line, _ = smamaterial.build_package_line("medium", "hv")
    assert line["unit_price_sek"] == 360.0 and line["markup_source"] == "default"
    assert line["smamaterial_amount_sek"] == 300.0  # grundbeloppet finns kvar


# --- offerten ---------------------------------------------------------------------

@pytest.fixture()
def qs(customers, monkeypatch):
    pytest.importorskip("sqlmodel")
    monkeypatch.setenv("DOCKIT_API_KEY", "x")
    from src.services import quote_service
    return quote_service


def draft(qs, size="__unset__", craftsman_id=None, apply_rot=False, markup=None, scope=None):
    from src.server.schemas.quote import QuoteDraftIn, QuoteLineIn
    kw = {} if size == "__unset__" else {"smamaterial_paket": size}
    payload = QuoteDraftIn(
        customer_name="Kund", customer_email="kund@example.se", craftsman_id=craftsman_id,
        job_summary="", apply_rot=apply_rot, markup_percent=markup, markup_scope=scope,
        lines=[
            QuoteLineIn(kind="work", description="Arbete", qty=2, unit_price_sek=500),
            QuoteLineIn(kind="material", description="Manuellt material", qty=1, unit_price_sek=100),
        ],
        **kw,
    )
    return qs.make_draft(payload=payload, session=None)


def package_lines(result):
    return [l for l in result["lines"] if l.get("price_source") == "smamaterial_paket"]


@pytest.mark.parametrize("size,amount", [("small", 150.0), ("medium", 300.0), ("large", 500.0)])
def test_make_draft_adds_package_line_and_totals(qs, size, amount):
    base = draft(qs)["subtotal_sek"]
    res = draft(qs, size)
    pk = package_lines(res)
    assert len(pk) == 1
    assert pk[0]["description"] == f"Småmaterial ({size})" and pk[0]["qty"] == 1.0
    assert pk[0]["unit_price_sek"] == amount and pk[0]["line_total_sek"] == amount
    assert pk[0]["line_type"] == "material" and pk[0]["is_rot_eligible"] is False
    assert res["lines"][-1] is pk[0] or res["lines"][-1]["price_source"] == "smamaterial_paket"
    assert base == 1100.0
    assert res["subtotal_sek"] == base + amount and res["total_sek"] == base + amount
    assert res["smamaterial_paket"] == size


def test_make_draft_without_package_is_unchanged(qs):
    res = draft(qs)
    assert package_lines(res) == []
    assert "smamaterial_paket" not in res and "smamaterial_warning" not in res
    assert draft(qs, None)["lines"] == res["lines"]


def test_make_draft_invalid_size_adds_warning_not_line(qs):
    res = draft(qs, "xl")
    assert package_lines(res) == []
    assert res["smamaterial_warning"] == smamaterial.WARNING_INVALID_SIZE
    assert res["subtotal_sek"] == 1100.0


def test_make_draft_craftsman_override(qs, customers):
    write_settings(customers, "hv", {"smamaterial_paket": {"medium": 350}})
    res = draft(qs, "medium", craftsman_id="hv")
    assert package_lines(res)[0]["unit_price_sek"] == 350.0
    assert draft(qs, "medium")["lines"][-1]["unit_price_sek"] == 300.0


def test_make_draft_quote_markup_does_not_touch_package(qs):
    res = draft(qs, "large", markup=10, scope="all")
    assert package_lines(res)[0]["unit_price_sek"] == 500.0
    work = [l for l in res["lines"] if l["kind"] == "work"][0]
    assert work["unit_price_sek"] == pytest.approx(550.0)


def test_make_draft_rot_unaffected_package_is_material(qs):
    without = draft(qs, apply_rot=True)
    with_pkg = draft(qs, "small", apply_rot=True)
    assert with_pkg["rot_discount_sek"] == without["rot_discount_sek"]
    assert with_pkg["subtotal_sek"] == without["subtotal_sek"] + 150.0
    assert with_pkg["total_sek"] == without["total_sek"] + 150.0


def test_material_draft_adds_package(qs):
    from src.server.schemas.quote import MaterialDraftIn, MaterialItemIn
    def run(size):
        return qs.material_draft(payload=MaterialDraftIn(
            customer_name="Kund", apply_rot=False, smamaterial_paket=size,
            material_items=[MaterialItemIn(raw="x", qty=1, unit="st", material_ref="FINNS-INTE-XYZ")],
        ), session=None)
    a, b = run(None), run("large")
    pk = package_lines(b)
    assert len(pk) == 1 and pk[0]["unit_price_sek"] == 500.0
    assert b["subtotal_sek"] == a["subtotal_sek"] + 500.0
    assert b["smamaterial_paket"] == "large"


def test_request_models_accept_field_optionally():
    pytest.importorskip("pydantic")
    from src.server.schemas.quote import MaterialDraftIn, QuoteDraftIn
    assert QuoteDraftIn(job_summary="", lines=[]).smamaterial_paket is None
    assert QuoteDraftIn(job_summary="", lines=[], smamaterial_paket="small").smamaterial_paket == "small"
    assert MaterialDraftIn(material_items=[]).smamaterial_paket is None
