from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Header
from sqlalchemy.orm import Session
from sqlalchemy import select
from pydantic import BaseModel

from src.services.quote_service import make_draft, create_quote, update_quote, material_draft
from src.services.favorites import (
    register_favorite_article,
    list_favorites_for_customer,
    delete_favorite_article,
    delete_all_favorites_for_customer,
    get_favorite_article,
)
from src.services.material_suggestions import get_material_suggestions
from src.services.pricing import get_price, price_notice_for, price_quote_line
from src.services import catalog_io

from src.server.db.session import get_session
from src.server.models import Quote, QuoteLine, Customer, MissingTaskSegment, MissingTaskSegment
from src.server.schemas.quote import QuoteDraftIn, MaterialDraftIn
from src.server.settings.config import settings
from material_list_parser import parse_material_text as _parse_material_text


# ==============================
# API KEY
# ==============================

API_KEY_HEADER_NAME = "X-DOCKIT-API-KEY"
API_KEY_VALUE = settings.dockit_api_key
if not API_KEY_VALUE:
    raise RuntimeError("DOCKIT_API_KEY saknas. Sätt env DOCKIT_API_KEY innan start.")


def verify_api_key(x_dockit_api_key: str = Header(None)) -> None:
    if x_dockit_api_key != API_KEY_VALUE:
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


router = APIRouter(
    prefix="/quotes",
    tags=["quotes"],
    dependencies=[Depends(verify_api_key)],
)


# ==============================
# HELPERS
# ==============================

def _serialize_quote(q: Quote, session: Session) -> dict:
    cust_name: Optional[str] = None
    cust_email: Optional[str] = None
    cust_phone: Optional[str] = None
    cust_address: Optional[str] = None
    cust_postcode: Optional[str] = None
    cust_city: Optional[str] = None
    cust_orgnr: Optional[str] = None
    cust_reverse_charge: Optional[bool] = None

    if getattr(q, "customer_id", None) is not None:
        cust = session.get(Customer, q.customer_id)
        if cust:
            cust_name = cust.name
            cust_email = getattr(cust, "email", None)
            cust_phone = getattr(cust, "phone", None)
            cust_address = getattr(cust, "address", None)
            cust_postcode = getattr(cust, "postcode", None)
            cust_city = getattr(cust, "city", None)
            cust_orgnr = getattr(cust, "orgnr", None)
            cust_reverse_charge = getattr(cust, "reverse_charge", None)

    lines = (
        session.exec(
            select(QuoteLine).where(QuoteLine.quote_id == q.id)
        ).scalars().all()
    )

    return {
        "id": q.id,
        "title": getattr(q, "title", f"Offert #{q.id}"),
        "status": getattr(q, "status", "draft"),
        "created_at": str(getattr(q, "created_at", "") or ""),
        "customer_name": cust_name,
        "customer_email": cust_email,
        "customer_id": getattr(q, "customer_id", None),
        "postcode": cust_postcode,
        "city": cust_city,
        "customer": {
            "name": cust_name,
            "email": cust_email,
            "phone": cust_phone,
            "address": cust_address,
            "postcode": cust_postcode,
            "city": cust_city,
            "orgnr": cust_orgnr,
            "reverse_charge": bool(cust_reverse_charge) if cust_reverse_charge is not None else False,
        },
        "subtotal_sek": float(getattr(q, "subtotal_sek", 0) or 0),
        "rot_discount_sek": float(getattr(q, "rot_discount_sek", 0) or 0),
        "total_sek": float(getattr(q, "total_sek", 0) or 0),
        "lines": [
            {
                "kind": l.kind,
                "ref": l.ref,
                "description": l.description,
                "qty": float(l.qty),
                "unit_price_sek": float(l.unit_price_sek),
                "line_total_sek": float(l.line_total_sek),
            }
            for l in lines
        ],
    }

def _list_quotes_impl(skip: int, limit: int, session: Session) -> List[dict]:
    rows = (
        session.exec(
            select(Quote).offset(skip).limit(limit)
        ).scalars().all()
    )
    return [_serialize_quote(q, session) for q in rows]


def _get_company_settings() -> dict:
    return {
        "company_name": "Dockit El AB",
        "address": "Exempelgatan 1",
        "address_line1": "Exempelgatan 1",
        "postcode": "414 00",
        "zip_code": "414 00",
        "city": "Göteborg",
        "country": "Sverige",
        "phone": "070-000 00 00",
        "email": "info@dockit.se",
        "contact_person": "Robin Charters-Rowe",
        "payment_terms": "30 dagar",
        "late_interest": "8 %",
        "bankgiro": "123-4567",
        "iban": "SE14 6000 0000 0004 3273 9211",
        "bic": "HANDSESS",
        "org_number": "5590-0000",
        "f_tax_text": "Ja",
        "logo_url": "/static/logos/elexab_safe/transparent.png",
    }


# ==============================
# LISTA
# ==============================

@router.get("", summary="Lista alla offerter")
@router.get("/", include_in_schema=False)
def list_quotes(
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    session: Session = Depends(get_session),
):
    return _list_quotes_impl(skip=skip, limit=limit, session=session)


# ==============================
# SKAPA & DRAFT
# ==============================

@router.post("/draft", summary="Beräkna offert (utkast)")
def draft_quote(payload: QuoteDraftIn, session: Session = Depends(get_session)):
    return make_draft(payload=payload, session=session)


@router.post("", summary="Spara offert")
def create_quote_endpoint(payload: QuoteDraftIn, session: Session = Depends(get_session)):
    result = create_quote(payload=payload, session=session)
    q = result if hasattr(result, "id") else session.get(Quote, result)
    if not q:
        raise HTTPException(status_code=500, detail="Offerten kunde inte hämtas efter skapande")
    return _serialize_quote(q, session)






# ==============================
# MISSING SEGMENTS (prod-ingest -> DB-kö)
# ==============================

class MissingSegmentsIn(BaseModel):
    segments: List[str]
    customer_id: Optional[int] = None
    quote_id: Optional[int] = None
    free_text: Optional[str] = None


def _normalize_segment_key(text: str) -> str:
    s = (text or "").strip().lower()
    return " ".join(s.split())


def _upsert_missing_segments(session: Session, segments: List[str]) -> Dict[str, Any]:
    if not segments:
        return {"received": 0, "upserted": 0}

    # Dedup per request (senaste exempel vinner)
    per_key: Dict[str, str] = {}
    for s in segments:
        example = str(s or "").strip()
        if not example:
            continue
        key = _normalize_segment_key(example)
        if not key:
            continue
        per_key[key] = example

    if not per_key:
        return {"received": len(segments), "upserted": 0}

    now = datetime.now(timezone.utc)
    upserted = 0

    for key, example in per_key.items():
        row = None
        try:
            if hasattr(session, "exec"):
                row = session.exec(select(MissingTaskSegment).where(MissingTaskSegment.segment_key == key)).first()
            else:
                row = session.execute(select(MissingTaskSegment).where(MissingTaskSegment.segment_key == key)).scalars().first()
        except Exception:
            row = None

        if row:
            row.count = int(row.count or 0) + 1
            row.example = example or row.example or ""
            row.last_seen_utc = now
            session.add(row)
        else:
            session.add(
                MissingTaskSegment(
                    segment_key=key,
                    example=example or key,
                    count=1,
                    first_seen_utc=now,
                    last_seen_utc=now,
                )
            )
        upserted += 1

    session.commit()
    return {"received": len(segments), "upserted": upserted}


@router.post("/missing-segments", summary="Skicka missing segments till admin-kö (DB)")
def ingest_missing_segments(payload: MissingSegmentsIn, session: Session = Depends(get_session)) -> Dict[str, Any]:
    segs = payload.segments or []
    cleaned = [str(s).strip()[:240] for s in segs if str(s or "").strip()]
    out = _upsert_missing_segments(session=session, segments=cleaned)
    return {"status": "ok", **out}

# ==============================
# FAVORITER
# ==============================

class FavoriteMaterialIn(BaseModel):
    customer_id: Optional[str] = None
    customer_email: Optional[str] = None
    customer_name: Optional[str] = None
    material_ref: str
    article_number: str


@router.post("/favorite-material")
def set_favorite_material(payload: FavoriteMaterialIn):
    cust_key = (
        payload.customer_id
        or payload.customer_email
        or payload.customer_name
    )
    if not cust_key:
        raise HTTPException(status_code=400, detail="customer-id or email required")

    register_favorite_article(
        customer_id=cust_key,
        material_ref=payload.material_ref,
        article_number=payload.article_number,
    )

    return {"status": "ok"}


@router.get("/favorite-materials")
def get_favorite_materials(
    customer_id: Optional[str] = Query(default=None),
    customer_email: Optional[str] = Query(default=None),
    customer_name: Optional[str] = Query(default=None),
):
    cust_key = customer_id or customer_email or customer_name
    if not cust_key:
        raise HTTPException(status_code=400, detail="customer-id or email required")

    return {
        "customer_id": cust_key,
        "favorites": list_favorites_for_customer(cust_key),
    }


@router.delete("/favorite-material")
def delete_favorite_material(
    material_ref: str = Query(...),
    customer_id: Optional[str] = Query(default=None),
    customer_email: Optional[str] = Query(default=None),
    customer_name: Optional[str] = Query(default=None),
):
    cust_key = customer_id or customer_email or customer_name
    if not cust_key:
        raise HTTPException(status_code=400, detail="customer-id or email required")

    deleted = delete_favorite_article(
        customer_id=cust_key,
        material_ref=material_ref,
    )

    return {"status": "ok", "deleted": deleted}


@router.delete("/favorite-materials")
def delete_all_favorite_materials(
    customer_id: Optional[str] = Query(default=None),
    customer_email: Optional[str] = Query(default=None),
    customer_name: Optional[str] = Query(default=None),
):
    cust_key = customer_id or customer_email or customer_name
    if not cust_key:
        raise HTTPException(status_code=400, detail="customer-id or email required")

    deleted = delete_all_favorites_for_customer(cust_key)
    return {"status": "ok", "deleted": deleted}


# ==============================
# MATERIAL SUGGESTIONS
# ==============================

@router.get("/material-suggestions")
def material_suggestions(
    material_ref: str,
    customer_id: Optional[str] = None,
    customer_email: Optional[str] = None,
    customer_name: Optional[str] = None,
):
    cust_key = customer_id or customer_email or customer_name
    suggestions = get_material_suggestions(
        customer_id=cust_key,
        material_ref=material_ref,
    )
    return {
        "customer_id": cust_key,
        "material_ref": material_ref,
        "suggestions": suggestions,
    }


# ==============================
# MATERIAL DRAFT
# ==============================

@router.post("/material-draft")
def quote_material_draft(payload: MaterialDraftIn, session: Session = Depends(get_session)):
    return material_draft(payload=payload, session=session)


# ==============================
# MATERIAL PARSE
# ==============================

class MaterialParseIn(BaseModel):
    text: str
    customer_email: Optional[str] = None
    craftsman_id: Optional[str] = None  # hantverkaren (rabattbrev/påslag), valfri


def _load_material_ref_map() -> dict:
    # Small, stable mapping file (tracked)
    from pathlib import Path
    import json

    path = Path("knowledge/catalogs/material_ref_map.json")
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _load_article_info_index() -> dict:
    """
    Returnerar {artikelnummer: {"benamning": str, "enhet": str}}
    Läser båda kataloger om de finns så UI kan visa namn/enhet även för Ahlsell-artiklar.
    """
    from pathlib import Path
    import json

    def _load_list(p: Path) -> list:
        if not p.exists():
            return []
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []

    # Prioritet: Ahlsell först för benämning/enhet om samma artikelnummer finns i båda
    ahlsell = catalog_io.load_ahlsell_rows(Path("knowledge/catalogs"))
    base = _load_list(Path("knowledge/catalogs/price_catalog.json"))

    idx: dict = {}

    def _ingest(rows: list) -> None:
        for row in rows:
            if not isinstance(row, dict):
                continue
            art = str(row.get("artikelnummer") or "").strip()
            if not art:
                continue
            name = str(row.get("benamning") or "").strip()
            unit = str(row.get("enhet") or "").strip()
            # only set if not already set (so earlier lists win)
            if art not in idx:
                idx[art] = {
                    "benamning": name,
                    "enhet": unit,
                }

    _ingest(ahlsell)
    _ingest(base)
    return idx


@router.post("/material-parse")
def quote_material_parse(payload: MaterialParseIn):
    parsed = _parse_material_text(payload.text)
    items = parsed.get("items") or []

    # Load maps/index once per request
    refmap = _load_material_ref_map()
    article_idx = _load_article_info_index()

    enriched = []
    for item in items:
        ref = item.get("material_ref")
        raw = item.get("raw")
        parsed_core = item.get("parsed_core")
        qty = item.get("qty")
        unit = item.get("unit")

        # resolve article_number (favorites -> refmap)
        article_number = None
        if payload.customer_email and ref:
            fav = get_favorite_article(payload.customer_email, ref)
            if fav:
                article_number = fav

        if not article_number and ref:
            rawmap = refmap.get(ref) or refmap.get(str(ref).upper())
            if rawmap:
                article_number = str(rawmap).strip()

        # Price: use shared pricing logic (supports Ahlsell + customer-specific)
        unit_price = 0.0
        price_info: Dict[str, Any] = {}
        try:
            if payload.craftsman_id and (ref and ref != "UNKNOWN" or article_number):
                # Hantverkarens netto + påslag (se pricing.price_quote_line)
                price_info = price_quote_line(
                    craftsman_id=payload.craftsman_id,
                    customer_id=payload.customer_email,
                    article_ref=str(ref if ref and ref != "UNKNOWN" else article_number),
                )
                unit_price = float(price_info["unit_price_sek"])
            elif payload.customer_email and ref and ref != "UNKNOWN":
                unit_price = float(get_price(payload.customer_email, str(ref)))
            elif payload.customer_email and article_number:
                unit_price = float(get_price(payload.customer_email, str(article_number)))
            elif ref and ref != "UNKNOWN":
                unit_price = float(get_price(None, str(ref)))
            elif article_number:
                unit_price = float(get_price(None, str(article_number)))
        except Exception:
            unit_price = 0.0

        # Name/unit: look up by article_number in either catalog
        article_name = ""
        unit_from_catalog = unit or "st"
        if article_number:
            info = article_idx.get(str(article_number).strip())
            if isinstance(info, dict):
                article_name = str(info.get("benamning") or "").strip()
                unit_from_catalog = str(info.get("enhet") or unit_from_catalog).strip() or unit_from_catalog

        enriched.append(
            {
                "raw": raw,
                "parsed_core": parsed_core,
                "qty": qty,
                "unit": unit,
                "material_ref": ref,
                "article_number": article_number,
                "article_name": article_name,
                "unit_price": unit_price,
                "unit_from_catalog": unit_from_catalog,
                **(
                    {
                        "price_source": price_info.get("price_source"),
                        "price_warning": price_info.get("price_warning"),
                    }
                    if price_info
                    else {}
                ),
            }
        )

    response: Dict[str, Any] = {
        "free_text": payload.text,
        "items": enriched,
    }
    notice = price_notice_for(payload.craftsman_id)
    if notice:
        response["price_notice"] = notice
    return response


# ==============================
# SHARE (token for customer link)
# ==============================

@router.get("/{quote_id}/share")
def get_quote_share(quote_id: int, session: Session = Depends(get_session)):
    q = session.get(Quote, quote_id)
    if not q:
        raise HTTPException(status_code=404, detail="Offerten hittades inte")

    # ensure token exists (for older quotes)
    if not getattr(q, "share_token", None):
        import secrets
        q.share_token = secrets.token_urlsafe(32)
        session.add(q)
        session.commit()
        session.refresh(q)

    token = str(getattr(q, "share_token") or "")
    share_url = f"/quotes/{quote_id}/document?token={token}"

    return {
        "quote_id": quote_id,
        "share_token": token,
        "share_url": share_url,
    }

# ==============================
# GET SINGLE QUOTE
# ==============================

@router.get("/{quote_id}")
def get_quote(quote_id: int, session: Session = Depends(get_session)):
    q = session.get(Quote, quote_id)
    if not q:
        raise HTTPException(status_code=404, detail="Offerten hittades inte")
    return _serialize_quote(q, session)



# ==============================
# UPDATE QUOTE (PUT)
# ==============================

@router.put("/{quote_id}")
def update_quote_endpoint(payload: QuoteDraftIn, quote_id: int, session: Session = Depends(get_session)):
    try:
        q = update_quote(quote_id=quote_id, payload=payload, session=session)
    except ValueError:
        raise HTTPException(status_code=404, detail="Offerten hittades inte")
    return _serialize_quote(q, session)

# ==============================
# QUOTE STATUS
# ==============================

class QuoteStatusIn(BaseModel):
    status: str


@router.put("/{quote_id}/status")
def update_quote_status(
    quote_id: int,
    payload: QuoteStatusIn,
    session: Session = Depends(get_session),
):
    allowed = {"draft", "sent", "accepted", "rejected"}
    status = (payload.status or "").strip().lower()
    if status not in allowed:
        raise HTTPException(status_code=400, detail=f"Invalid status: {status}")

    q = session.get(Quote, quote_id)
    if not q:
        raise HTTPException(status_code=404, detail="Offerten hittades inte")

    q.status = status
    session.add(q)
    session.commit()
    session.refresh(q)
    return _serialize_quote(q, session)
