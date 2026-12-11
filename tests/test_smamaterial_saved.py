"""Småmaterialpaketet när offerten sparas/uppdateras, belopp 0 och dubbletter."""
import json
from pathlib import Path

import pytest

from src.services import pricing, smamaterial

pytest.importorskip("sqlmodel")
from sqlmodel import Session, SQLModel, create_engine, select  # noqa: E402


@pytest.fixture()
def customers(tmp_path, monkeypatch):
    d = tmp_path / "customers"
    monkeypatch.setattr(pricing, "CUSTOMERS_DIR", d)
    monkeypatch.setattr(pricing, "_global_default_markup_pct", lambda: None)
    monkeypatch.setattr(pricing, "_append_json_line", lambda *a, **k: None)
    pricing._load_customer_price_list.cache_clear()
    return d


@pytest.fixture()
def env(customers, monkeypatch):
    monkeypatch.setenv("DOCKIT_API_KEY", "x")
    from src.server.models import Customer, Quote, QuoteLine  # noqa: F401
    from src.services import quote_service

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        yield quote_service, session


def settings(customers: Path, craftsman: str, data: dict) -> None:
    p = customers / craftsman
    p.mkdir(parents=True, exist_ok=True)
    (p / "markup.json").write_text(json.dumps(data), encoding="utf-8")


def payload(size="__unset__", lines=None, craftsman_id=None, markup=None, scope=None):
    from src.server.schemas.quote import QuoteDraftIn, QuoteLineIn
    kw = {} if size == "__unset__" else {"smamaterial_paket": size}
    if lines is None:
        lines = [
            QuoteLineIn(kind="work", description="Arbete", qty=2, unit_price_sek=500),
            QuoteLineIn(kind="material", description="Material", qty=1, unit_price_sek=100),
        ]
    return QuoteDraftIn(
        customer_name="Kund", customer_email="kund@example.se", craftsman_id=craftsman_id,
        job_summary="", apply_rot=False, markup_percent=markup, markup_scope=scope,
        lines=lines, **kw,
    )


def pkg_line(size="medium", price=300.0):
    from src.server.schemas.quote import QuoteLineIn
    return QuoteLineIn(kind="material", description=f"Småmaterial ({size})", qty=1,
                       unit_price_sek=price, ref="SMAMATERIAL-PAKET")


def db_lines(session, quote_id):
    from src.server.models import QuoteLine
    return session.exec(select(QuoteLine).where(QuoteLine.quote_id == quote_id)).all()


def db_packages(session, quote_id):
    return [l for l in db_lines(session, quote_id) if l.ref == "SMAMATERIAL-PAKET"]


BASE_LINES = [
    ("work", "Arbete", 2, 500),
    ("material", "Material", 1, 100),
]


def as_in(session, quote_id, extra=()):
    from src.server.schemas.quote import QuoteLineIn
    out = [QuoteLineIn(kind=l.kind, description=l.description, qty=l.qty,
                       unit_price_sek=l.unit_price_sek, ref=l.ref) for l in db_lines(session, quote_id)]
    return out


# --- create_quote -----------------------------------------------------------------

@pytest.mark.parametrize("size,amount", [("small", 150.0), ("medium", 300.0), ("large", 500.0)])
def test_create_saves_package_line_and_totals(env, size, amount):
    qs, session = env
    q = qs.create_quote(payload=payload(size), session=session)
    pk = db_packages(session, q.id)
    assert len(pk) == 1 and pk[0].unit_price_sek == amount and pk[0].qty == 1
    assert pk[0].description == f"Småmaterial ({size})" and pk[0].kind == "material"
    assert q.subtotal_sek == 1100.0 + amount and q.total_sek == 1100.0 + amount


def test_create_without_package_unchanged(env):
    qs, session = env
    q = qs.create_quote(payload=payload(), session=session)
    assert db_packages(session, q.id) == [] and q.subtotal_sek == 1100.0


def test_create_does_not_duplicate_existing_package_line(env):
    qs, session = env
    from src.server.schemas.quote import QuoteLineIn
    lines = payload().lines + [pkg_line("small", 150.0), pkg_line("small", 150.0)]
    q = qs.create_quote(payload=payload("medium", lines=lines), session=session)
    pk = db_packages(session, q.id)
    assert len(pk) == 1 and pk[0].unit_price_sek == 300.0  # ersatt av vald storlek


def test_create_keeps_existing_package_line_when_field_omitted(env):
    qs, session = env
    lines = payload().lines + [pkg_line("large", 500.0)]
    q = qs.create_quote(payload=payload(lines=lines), session=session)
    pk = db_packages(session, q.id)
    assert len(pk) == 1 and pk[0].unit_price_sek == 500.0
    assert q.subtotal_sek == 1600.0


def test_create_removes_existing_package_line_when_null(env):
    qs, session = env
    lines = payload().lines + [pkg_line()]
    q = qs.create_quote(payload=payload(None, lines=lines), session=session)
    assert db_packages(session, q.id) == [] and q.subtotal_sek == 1100.0


def test_create_invalid_size_keeps_existing(env):
    qs, session = env
    lines = payload().lines + [pkg_line("small", 150.0)]
    q = qs.create_quote(payload=payload("xl", lines=lines), session=session)
    assert len(db_packages(session, q.id)) == 1


def test_create_craftsman_override(env, customers):
    qs, session = env
    settings(customers, "hv", {"smamaterial_paket": {"medium": 350}})
    q = qs.create_quote(payload=payload("medium", craftsman_id="hv"), session=session)
    assert db_packages(session, q.id)[0].unit_price_sek == 350.0


# --- update_quote -----------------------------------------------------------------

def test_update_adds_changes_and_removes_package(env):
    qs, session = env
    q = qs.create_quote(payload=payload(), session=session)
    assert db_packages(session, q.id) == []

    # lägg till
    qs.update_quote(quote_id=q.id, payload=payload("small", lines=as_in(session, q.id)), session=session)
    assert [p.unit_price_sek for p in db_packages(session, q.id)] == [150.0]
    session.refresh(q)
    assert q.subtotal_sek == 1250.0

    # byt storlek (klienten skickar tillbaka raderna inklusive paketraden)
    qs.update_quote(quote_id=q.id, payload=payload("large", lines=as_in(session, q.id)), session=session)
    pk = db_packages(session, q.id)
    assert len(pk) == 1 and pk[0].unit_price_sek == 500.0 and pk[0].description == "Småmaterial (large)"
    session.refresh(q)
    assert q.subtotal_sek == 1600.0

    # behåll när fältet utelämnas
    qs.update_quote(quote_id=q.id, payload=payload(lines=as_in(session, q.id)), session=session)
    assert [p.unit_price_sek for p in db_packages(session, q.id)] == [500.0]

    # ta bort med null
    qs.update_quote(quote_id=q.id, payload=payload(None, lines=as_in(session, q.id)), session=session)
    assert db_packages(session, q.id) == []
    session.refresh(q)
    assert q.subtotal_sek == 1100.0


def test_update_without_package_line_in_lines_keeps_nothing_when_omitted(env):
    qs, session = env
    q = qs.create_quote(payload=payload("small"), session=session)
    from src.server.schemas.quote import QuoteLineIn
    only_base = [QuoteLineIn(kind=k, description=d, qty=n, unit_price_sek=p) for k, d, n, p in BASE_LINES]
    qs.update_quote(quote_id=q.id, payload=payload(lines=only_base), session=session)
    # utelämnat fält + klienten skickar inte paketraden => paketet finns inte kvar
    assert db_packages(session, q.id) == []


def test_update_markup_does_not_touch_kept_package(env):
    qs, session = env
    q = qs.create_quote(payload=payload("medium"), session=session)
    qs.update_quote(quote_id=q.id, payload=payload(lines=as_in(session, q.id), markup=10, scope="all"), session=session)
    assert [p.unit_price_sek for p in db_packages(session, q.id)] == [300.0]
    work = [l for l in db_lines(session, q.id) if l.kind == "work"][0]
    assert work.unit_price_sek == pytest.approx(550.0)


def test_update_duplicate_package_lines_collapse_to_one(env):
    qs, session = env
    q = qs.create_quote(payload=payload(), session=session)
    lines = as_in(session, q.id) + [pkg_line(), pkg_line()]
    qs.update_quote(quote_id=q.id, payload=payload(lines=lines), session=session)
    assert len(db_packages(session, q.id)) == 1


# --- belopp 0 ---------------------------------------------------------------------

def test_zero_amount_means_no_line(customers):
    settings(customers, "hv", {"smamaterial_paket": {"small": 0}})
    assert smamaterial.build_package_line("small", "hv") == (None, None)
    assert smamaterial.build_package_line("medium", "hv")[0]["unit_price_sek"] == 300.0


def test_zero_amount_removes_existing_package_in_draft(customers, monkeypatch):
    monkeypatch.setenv("DOCKIT_API_KEY", "x")
    from src.services import quote_service
    settings(customers, "hv", {"smamaterial_paket": {"small": 0}})
    lines = payload().lines + [pkg_line("small", 150.0)]
    res = quote_service.make_draft(payload=payload("small", lines=lines, craftsman_id="hv"), session=None)
    assert [l for l in res["lines"] if l.get("ref") == "SMAMATERIAL-PAKET"] == []
    assert res["subtotal_sek"] == 1100.0


def test_zero_amount_in_create(env, customers):
    qs, session = env
    settings(customers, "hv", {"smamaterial_paket": {"large": 0}})
    q = qs.create_quote(payload=payload("large", craftsman_id="hv"), session=session)
    assert db_packages(session, q.id) == [] and q.subtotal_sek == 1100.0


# --- utkast: dubbletter -------------------------------------------------------------

def test_draft_replaces_existing_package_line_instead_of_adding(customers, monkeypatch):
    monkeypatch.setenv("DOCKIT_API_KEY", "x")
    from src.services import quote_service
    lines = payload().lines + [pkg_line("small", 150.0)]
    res = quote_service.make_draft(payload=payload("large", lines=lines), session=None)
    pk = [l for l in res["lines"] if l.get("ref") == "SMAMATERIAL-PAKET"]
    assert len(pk) == 1 and pk[0]["unit_price_sek"] == 500.0
    assert res["subtotal_sek"] == 1600.0
    kept = quote_service.make_draft(payload=payload(lines=lines), session=None)
    pk2 = [l for l in kept["lines"] if l.get("ref") == "SMAMATERIAL-PAKET"]
    assert len(pk2) == 1 and pk2[0]["unit_price_sek"] == 150.0
