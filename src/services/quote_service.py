from typing import Dict, Any, List, Optional
import secrets

from sqlmodel import Session, select

from src.server.models import Quote, QuoteLine, Customer
from src.server.schemas.quote import QuoteDraftIn, MaterialDraftIn

# Fri text-tolkning
from free_text_interpreter import interpret_free_text

# ROT-beräkning
from src.rot_calculator import RotConfig, apply_rot_to_lines
from src.services.atl_lookup import get_atl_time_minutes

# Prislogik
from src.services.pricing import get_price
from src.services.work_profiles import load_work_profiles

# Standardtimpris för arbete (kan ändras på ett ställe)
DEFAULT_HOURLY_RATE = 800.0


def _get_hourly_rate(payload: QuoteDraftIn) -> float:
    """
    Hämtar timpris för arbete.

    Logik:
      1) Om payload.hourly_rate finns och är > 0 → använd det.
      2) Annars använd DEFAULT_HOURLY_RATE.
    """
    rate = getattr(payload, "hourly_rate", None)
    try:
        rate_f = float(rate)
        if rate_f > 0:
            return rate_f
    except (TypeError, ValueError):
        pass
    return DEFAULT_HOURLY_RATE


def _calc_totals(payload: QuoteDraftIn) -> Dict[str, float]:
    """
    Enkel beräkning av subtotal, ROT och total utifrån payload.lines.

    Används i create_quote (där raderna redan är satta från frontend).
    Här gör vi ännu ingen ROT-beräkning – den sköts i make_draft-flödet.
    """
    subtotal = 0.0
    for l in payload.lines:
        qty = float(getattr(l, "qty", 0) or 0)
        price = float(getattr(l, "unit_price_sek", 0) or 0)
        subtotal += qty * price

    rot_discount = 0.0
    total = subtotal - rot_discount

    return {
        "subtotal": subtotal,
        "rot_discount": rot_discount,
        "total": total,
    }


def _build_lines_from_payload(payload: QuoteDraftIn) -> List[Dict[str, Any]]:
    """
    Bygger upp radstrukturen (lines) från befintligt payload.lines,
    i samma struktur som make_draft använder internt.
    """
    out_lines: List[Dict[str, Any]] = []
    for l in payload.lines:
        qty = float(getattr(l, "qty", 0) or 0)
        price = float(getattr(l, "unit_price_sek", 0) or 0)
        out_lines.append(
            {
                "kind": getattr(l, "kind", None),
                "ref": getattr(l, "ref", None),
                "description": getattr(l, "description", None),
                "qty": qty,
                "unit_price_sek": price,
                "line_total_sek": qty * price,
            }
        )
    return out_lines


def _format_description(label: str, text_segment: Any) -> str:
    """
    Gör om text till offert-snygg beskrivning.

    Regler:
      - "byta ..."       → "Byte av ..."
      - "installera ..." → "Installation av ..."
      - "montera ..."    → "Montering av ..."
      - "sätta upp ..."  → "Montering av ..."

      Interna fraser:
      - "och installera ..." → "och installation av ..."
      - "och sätta upp ..."  → "och montering av ..."

      Först försöker vi med kundens text_segment.
      Om det inte funkar används taskens label.
    """
    def transform(phrase: str) -> str:
        p = phrase.strip()
        if not p:
            return ""

        lower = p.lower()

        # Verb i början
        if lower.startswith("byta "):
            tail = p[5:].lstrip()
            p = f"Byte av {tail}"
            lower = p.lower()
        elif lower.startswith("installera "):
            tail = p[11:].lstrip()
            p = f"Installation av {tail}"
            lower = p.lower()
        elif lower.startswith("montera "):
            tail = p[8:].lstrip()
            p = f"Montering av {tail}"
            lower = p.lower()
        elif lower.startswith("sätta upp "):
            tail = p[9:].lstrip()
            p = f"Montering av {tail}"
            lower = p.lower()

        # Hjälpfunktion för att byta interna fraser utan att tappa resten av texten
        def replace_inner(source: str, find: str, replacement: str) -> str:
            s_lower = source.lower()
            idx = s_lower.find(find)
            if idx == -1:
                return source
            tail = source[idx + len(find):].lstrip()
            # Behåll allt före frasen, lägg till replacement och sedan tail
            return source[:idx] + replacement + " " + tail

        # "och installera ..." → "och installation av ..."
        p = replace_inner(p, " och installera ", " och installation av")
        # "och sätta upp ..." → "och montering av ..."
        p = replace_inner(p, " och sätta upp ", " och montering av")

        # Se till att första bokstaven är versal
        if p:
            p = p[0].upper() + p[1:]

        return p

    # 1) Försök forma om kundens textsegment
    if isinstance(text_segment, str) and text_segment.strip():
        transformed = transform(text_segment)
        if transformed:
            return transformed

    # 2) Fallback: använd label
    if isinstance(label, str) and label.strip():
        transformed = transform(label)
        if transformed:
            return transformed

    return "Arbetsmoment"


def _build_work_lines_from_interpretation(
    interpretation: Dict[str, Any],
    hourly_rate: float,
) -> List[Dict[str, Any]]:
    """
    Bygger automatiska arbetsrader (work) baserat på interpretation.tasks.
    """
    tasks = interpretation.get("tasks") or []
    lines: List[Dict[str, Any]] = []

    for t in tasks:
        time_minutes_total = float(t.get("time_minutes_total", 0) or 0)
        quantity_units = float(t.get("quantity", 0) or 0)

        qty_hours = time_minutes_total / 60.0 if time_minutes_total > 0 else 0.0

        if qty_hours > 0:
            qty = qty_hours
        elif quantity_units > 0:
            qty = quantity_units
        else:
            qty = 1.0

        label = t.get("label") or t.get("task_id") or "Arbetsmoment"
        text_segment = t.get("text_segment") or ""
        description = _format_description(label, text_segment)

        line_total = qty * hourly_rate

        line = {
            "kind": "work",
            "ref": t.get("task_id"),
            "description": description,
            "qty": qty,
            "unit_price_sek": hourly_rate,
            "line_total_sek": line_total,
        }
        lines.append(line)

    return lines


def _build_material_lines_from_interpretation(
    interpretation: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """
    Bygger materialrader (kind: "material") baserat på interpretation.tasks[].materials.

    Mappingarna anger:
      - vilka artiklar som behövs (ref, description)
      - ungefär hur många (quantity_per_unit osv.)
    Pris sätts inte här, utan via pricing.get_price.
    """
    tasks = interpretation.get("tasks") or []
    material_lines: List[Dict[str, Any]] = []

    for t in tasks:
        materials = t.get("materials") or []
        if not isinstance(materials, list):
            continue

        try:
            task_qty = float(t.get("quantity") or 1.0)
        except (TypeError, ValueError):
            task_qty = 1.0

        for m in materials:
            if not isinstance(m, dict):
                continue

            ref = (
                m.get("ref")
                or m.get("id")
                or m.get("sku")
                or m.get("article_number")
                or m.get("material_id")
            )

            desc = (
                m.get("description")
                or m.get("name")
                or m.get("label")
                or "Material"
            )

            raw_qty = m.get("quantity")
            if raw_qty is None:
                raw_qty = m.get("qty")

            per_unit = m.get("quantity_per_unit") or m.get("per_unit")

            if raw_qty is not None:
                try:
                    qty = float(raw_qty)
                except (TypeError, ValueError):
                    qty = 1.0
            elif per_unit is not None:
                try:
                    per_unit_f = float(per_unit)
                except (TypeError, ValueError):
                    per_unit_f = 1.0
                qty = per_unit_f * task_qty
            else:
                qty = task_qty if task_qty > 0 else 1.0

            unit_price = 0.0
            line_total = qty * unit_price

            line = {
                "kind": "material",
                "ref": ref,
                "description": desc,
                "qty": qty,
                "unit_price_sek": unit_price,
                "line_total_sek": line_total,
            }
            material_lines.append(line)

    return material_lines


def _apply_pricelist_to_material_lines(
    lines: List[Dict[str, Any]],
    price_lookup: Dict[str, float],
) -> None:
    """
    Legacy-funktion för prislista (ej aktiv i nya flödet).
    Ligger kvar om vi vill återanvända mönstret senare.
    """
    if not price_lookup:
        return

    for l in lines:
        if l.get("kind") != "material":
            continue

        ref = l.get("ref")
        if not ref:
            continue

        unit_price = price_lookup.get(ref)
        if unit_price is None:
            continue

        try:
            unit_price_f = float(unit_price)
        except (TypeError, ValueError):
            continue

        l["unit_price_sek"] = unit_price_f
        qty = float(l.get("qty", 0) or 0)
        l["line_total_sek"] = qty * unit_price_f



def _apply_markup_to_lines(lines: List[Dict[str, Any]], markup_percent: Any, markup_scope: Any) -> None:
    """
    Applicerar procentpåslag på unit_price_sek och uppdaterar line_total_sek.
    scope: work | material | all (allt annat => ingen markup).
    markup_percent: 0–100 (allt annat => ingen markup).
    """
    try:
        p = float(markup_percent) if markup_percent is not None else 0.0
    except (TypeError, ValueError):
        p = 0.0

    if p <= 0:
        return
    if p > 100:
        p = 100.0

    scope = str(markup_scope or "").strip().lower()
    if scope not in ("work", "material", "all"):
        return

    factor = 1.0 + (p / 100.0)

    for l in lines:
        kind = (l.get("kind") or "").strip().lower()
        if scope != "all" and kind != scope:
            continue

        try:
            unit = float(l.get("unit_price_sek", 0) or 0.0)
            qty  = float(l.get("qty", 0) or 0.0)
        except (TypeError, ValueError):
            continue

        unit2 = unit * factor
        l["unit_price_sek"] = unit2
        l["line_total_sek"] = qty * unit2

def make_draft(*, payload: QuoteDraftIn, session: Session, interpretation_override: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Beräknar ett offertutkast baserat på inkommande data.

    Flöde:
      - Om interpretation_override skickas in används den direkt (t.ex. från GPT-match).
      - Annars: Tolka job_summary (fri text) → interpretation via interpret_free_text.
      - Om payload.lines saknas:
            * skapa arbetsrader (work) från tasks
            * skapa materialrader (material) från tasks[].materials
      - Sätt timpris för arbete.
      - Sätt materialpriser via pricing.get_price.
      - Räkna subtotal, ROT och total.
    """
    # 1) Tolkning av fri text eller override
    interpretation: Optional[Dict[str, Any]] = interpretation_override

    if interpretation is None:
        summary_text = getattr(payload, "job_summary", None)
        if not (isinstance(summary_text, str) and summary_text.strip()):
            summary_text = getattr(payload, "free_text", None)

        if isinstance(summary_text, str) and summary_text.strip():
            raw_text = summary_text.strip()
            final_text = raw_text

            # Optional GPT text cleaning/segmentation (FAS0/FAS1) with deterministic fallback
            try:
                import os
                enable = (os.getenv('DOCKIT_ENABLE_GPT_CLEANING') or '').strip().lower() in {'1','true','yes','on'}
            except Exception:
                enable = False

            if enable:
                try:
                    import os
                    import concurrent.futures
                    from src.services.ai_specs import load_text_cleaner_spec
                    from src.services.ai_client import AIClient

                    timeout_s = float((os.getenv('DOCKIT_GPT_CLEAN_TIMEOUT_S') or '4').strip())

                    def _run_clean():
                        spec = load_text_cleaner_spec()
                        client = AIClient()
                        return client.generate_text_segments(spec=spec, job_text=raw_text)

                    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
                        fut = ex.submit(_run_clean)
                        res = fut.result(timeout=timeout_s)

                    clean_segments = res.get('clean_segments') or []
                    segments_out = []
                    if isinstance(clean_segments, list):
                        for item in clean_segments:
                            if isinstance(item, dict):
                                if 'segment_text' in item:
                                    txt = str(item.get('segment_text') or '').strip()
                                elif 'text' in item:
                                    txt = str(item.get('text') or '').strip()
                                else:
                                    txt = str(item).strip()
                            else:
                                txt = str(item or '').strip()
                            if txt:
                                segments_out.append(txt)

                    if segments_out:
                        final_text = ". ".join(segments_out) + "."
                except Exception:
                    final_text = raw_text

            interpretation = interpret_free_text(final_text)

    # 2) Timpris
    hourly_rate = _get_hourly_rate(payload)

    # 3) Bygg rader
    if payload.lines:
        out_lines = _build_lines_from_payload(payload)
    else:
        if interpretation is not None:
            work_lines = _build_work_lines_from_interpretation(interpretation, hourly_rate)
            material_lines = _build_material_lines_from_interpretation(interpretation)
            out_lines = work_lines + material_lines
        else:
            out_lines = []

    # 3b) line_type + ROT-flagga på alla rader
    for l in out_lines:
        kind = l.get("kind")
        line_type = "work" if kind == "work" else "material"
        l["line_type"] = line_type
        l["is_rot_eligible"] = line_type == "work"

    # 3c) Prislogik för materialrader
    # Använd kundens e-post som primär identitet (fallback: namn)
    customer_id: Optional[str] = (
        getattr(payload, "customer_email", None)
        or getattr(payload, "customer_name", None)
    )

    for l in out_lines:
        if l.get("kind") != "material":
            # se till att work-rader åtminstone har korrekt line_total
            qty_existing = float(l.get("qty", 0) or 0.0)
            unit_existing = float(l.get("unit_price_sek", 0) or 0.0)
            l["line_total_sek"] = qty_existing * unit_existing
            continue

        ref = l.get("ref")
        if not ref:
            unit_price_existing = float(l.get("unit_price_sek", 0) or 0.0)
            qty_existing = float(l.get("qty", 0) or 0.0)
            l["unit_price_sek"] = unit_price_existing
            l["line_total_sek"] = qty_existing * unit_price_existing
            continue

        unit_price = get_price(customer_id, str(ref))
        l["unit_price_sek"] = unit_price
        qty = float(l.get("qty", 0) or 0.0)
        l["line_total_sek"] = qty * unit_price

    # 3d) Optional markup (före ROT)
    markup_percent = getattr(payload, 'markup_percent', None)
    markup_scope = getattr(payload, 'markup_scope', None)
    _apply_markup_to_lines(out_lines, markup_percent, markup_scope)

    # 4) Subtotal (före ROT)
    subtotal = 0.0
    for l in out_lines:
        qty = float(l.get("qty", 0) or 0)
        price = float(l.get("unit_price_sek", 0) or 0)
        subtotal += qty * price

    # 5) ROT
    rot_discount = 0.0
    rot_summary: Optional[Dict[str, Any]] = None

    if getattr(payload, "apply_rot", False):
        rot_config = RotConfig(
            rot_rate=0.30,
            max_per_person_sek=50_000,
            num_persons=1,
        )

        prepared_lines: List[Dict[str, Any]] = []
        for l in out_lines:
            line_total = float(l.get("line_total_sek", 0) or 0)
            prepared = dict(l)
            prepared["total_price_sek"] = line_total
            prepared_lines.append(prepared)

        updated_lines, rot_summary = apply_rot_to_lines(prepared_lines, rot_config)
        out_lines = updated_lines
        rot_discount = float(rot_summary.get("rot_amount_sek", 0) or 0)

    total = subtotal - rot_discount

    # 6) Tolkad arbetstid (om interpretation finns)
    interpreted_hours = 0.0
    if interpretation is not None:
        try:
            interpreted_hours = float(
                (interpretation.get("totals") or {}).get("total_time_hours", 0.0) or 0.0
            )
        except (TypeError, ValueError):
            interpreted_hours = 0.0

    # 7) Svar till klient
    result: Dict[str, Any] = {
        "id": None,
        "title": f"Preliminär offert för {getattr(payload, 'customer_name', '')}".strip(),
        "customer_name": getattr(payload, "customer_name", None),
        "subtotal_sek": subtotal,
        "rot_discount_sek": rot_discount,
        "total_sek": total,
        "hourly_rate_sek": hourly_rate,
        "interpreted_work_hours": interpreted_hours,
        "lines": out_lines,
    }

    if rot_summary is not None:
        result["rot_summary"] = rot_summary

    if interpretation is not None:
        result["interpretation"] = interpretation

    return result


def create_quote(*, payload: QuoteDraftIn, session: Session) -> Quote:
    """
    Skapar och sparar en offert plus rader i databasen,
    baserat på samma payload-struktur som make_draft använder.
    """
    # Hämta eller skapa kund
    customer_id = getattr(payload, "customer_id", None)
    email = getattr(payload, "customer_email", None)
    name = getattr(payload, "customer_name", None)

    cust = None
    if customer_id:
        try:
            cust = session.get(Customer, int(customer_id))
        except Exception:
            cust = None

    if not cust and email:
        cust = session.exec(select(Customer).where(Customer.email == email)).first()
    if not cust and name:
        cust = session.exec(select(Customer).where(Customer.name == name)).first()

    if not cust:
        cust = Customer(
            name=name or "Okänd kund",
            email=email,
        )
        session.add(cust)
        session.commit()
        session.refresh(cust)

    # Skapa offert
    quote = Quote(
        customer_id=cust.id,
        title=f"Offert för {name or 'kund'}".strip(),
        status="draft",
        subtotal_sek=0.0,
        rot_discount_sek=0.0,
        total_sek=0.0,
        hourly_rate_sek=_get_hourly_rate(payload),
    )
    session.add(quote)
    session.commit()
    session.refresh(quote)

    # Rader
    lines_data = _build_lines_from_payload(payload)
    for ld in lines_data:
        ql = QuoteLine(
            quote_id=quote.id,
            kind=ld.get("kind"),
            ref=ld.get("ref"),
            description=ld.get("description"),
            qty=ld.get("qty"),
            unit_price_sek=ld.get("unit_price_sek"),
            line_total_sek=ld.get("line_total_sek"),
        )
        session.add(ql)
    session.commit()

    # Uppdatera totals (enkel version)
    totals = _calc_totals(payload)
    quote.subtotal_sek = totals["subtotal"]
    quote.rot_discount_sek = totals["rot_discount"]
    quote.total_sek = totals["total"]
    session.add(quote)
    session.commit()
    session.refresh(quote)

    return quote
