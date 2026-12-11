"""
/sandbox/gpt-to-quote-draft

Kopplar GPT-flödet (workplan -> task matching) till hela offertmotorn:
job_text -> generate_workplan -> match_segments_to_tasks -> interpretation
-> make_draft(interpretation_override=...) -> komplett offertutkast (pris, ROT, markup, material).

Routern delar prefix (/sandbox) och admin-nyckel med src/server/api/sandbox.py
och registreras i src/server/main.py.
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from src.server.api.sandbox import verify_admin_key
from src.server.db.session import get_session
from src.server.schemas.quote import QuoteDraftIn
from src.services.quote_service import make_draft
from src.services.task_time import total_task_minutes


class GPTToQuoteDraftRequest(BaseModel):
    job_text: str
    language: Optional[str] = "sv"
    customer_name: Optional[str] = None
    customer_email: Optional[str] = None
    apply_rot: bool = False
    hourly_rate: Optional[float] = None
    markup_percent: Optional[float] = None
    markup_scope: Optional[str] = None
    # None = env DOCKIT_GPT_MATCH_MIN_CONFIDENCE, annars 0,75
    min_confidence: Optional[float] = None


router = APIRouter(
    prefix="/sandbox",
    tags=["sandbox"],
    dependencies=[Depends(verify_admin_key)],
)


def build_interpretation_from_gpt_matches(
    *,
    job_text: str,
    segments: List[Dict[str, Any]],
    matches: List[Any],
    all_tasks: List[Dict[str, Any]],
    min_confidence: Optional[float] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """
    Bygger samma interpretation-struktur som free_text_interpreter.interpret_free_text
    returnerar ({free_text, tasks, totals, meta, missing_segments}), men utifrån GPT-matchade
    segments. Returnerar (interpretation, unmatched).

    Tid per enhet (manuell eller ATL) och task-fälten byggs av
    free_text_interpreter.build_task_result så att tidslogiken inte dupliceras.
    GPT-antalet ersätter det tolkade antalet, och totaltiden räknas om med
    samma formel: setup en gång + tid per enhet × antal.
    Material skickas vidare orörda (ref, quantity_per_unit, sales_length_m, ...);
    make_draft räknar mängden själv, precis som för fri text.
    """
    from free_text_interpreter import build_task_result
    from src.services.gpt_segment_match import assess_gpt_match, resolve_min_confidence

    threshold = resolve_min_confidence(min_confidence)
    tasks_by_id: Dict[str, Dict[str, Any]] = {}
    for t in all_tasks:
        tid = str(t.get("task_id") or "").strip()
        if tid:
            tasks_by_id.setdefault(tid, t)

    out_tasks: List[Dict[str, Any]] = []
    unmatched: List[Dict[str, Any]] = []
    seen_segment_ids = set()

    for m in matches:
        if not isinstance(m, dict):
            continue
        sid = m.get("segment_id")
        stx = str(m.get("segment_text") or "").strip()
        if sid:
            seen_segment_ids.add(sid)

        tid = str(m.get("matched_task_id") or "").strip()
        if m.get("needs_new_task") is True or not tid:
            unmatched.append({"segment_id": sid, "segment_text": stx, "reason": "needs_new_task"})
            continue

        task_def = tasks_by_id.get(tid)
        if task_def is None:
            # GPT får inte hitta på task_id – behandla som omatchat i stället för att faila.
            unmatched.append(
                {"segment_id": sid, "segment_text": stx, "reason": "unknown_task_id", "matched_task_id": tid}
            )
            continue

        try:
            gpt_quantity = float(m.get("quantity"))
        except (TypeError, ValueError):
            gpt_quantity = None
        if gpt_quantity is not None and (not math.isfinite(gpt_quantity) or gpt_quantity <= 0):
            gpt_quantity = None

        other_texts = [
            str(seg.get("segment_text") or "")
            for seg in segments
            if seg.get("segment_id") != sid and seg.get("segment_text")
        ]
        decision = assess_gpt_match(
            segment_text=stx,
            job_text=job_text,
            gpt_quantity=gpt_quantity,
            confidence=m.get("confidence"),
            task_def=task_def,
            other_segment_texts=other_texts,
            min_confidence=threshold,
        )
        if decision["action"] != "accept":
            unmatched.append(
                {
                    "segment_id": sid,
                    "segment_text": stx,
                    "reason": decision["reason"],
                    "detail": decision["detail"],
                    "clarification_question": decision["question"],
                    "matched_task_id": tid,
                    "confidence": m.get("confidence"),
                }
            )
            continue

        quantity = float(decision["quantity"])
        entry = build_task_result(task_def=task_def, matched_pattern="", text_segment=stx)
        per_unit = float(entry.get("time_minutes_per_unit") or 0.0)
        setup = float(entry.get("time_minutes_setup") or 0.0)
        entry["matched_pattern"] = "gpt_match"
        entry["quantity"] = quantity
        entry["segment_id"] = sid
        entry["match_source"] = "gpt"
        entry["confidence"] = m.get("confidence")
        entry["reason"] = m.get("reason")
        entry["gpt_quantity"] = gpt_quantity
        entry["quantity_adjusted"] = bool(decision["quantity_adjusted"])
        if decision.get("explicit_minutes"):
            minutes = float(decision["explicit_minutes"])
            entry["time_minutes_total"] = minutes
            entry["time_minutes_per_unit"] = minutes / quantity if quantity else minutes
            entry["time_source"] = "explicit_text"
            entry["explicit_time_minutes"] = minutes
        else:
            entry["time_minutes_total"] = total_task_minutes(per_unit, quantity, setup)
        if decision.get("materials") is not None:
            entry["materials"] = decision["materials"]
        if decision.get("cable_designation"):
            entry["cable_designation"] = decision["cable_designation"]
        if decision.get("cable_label"):
            entry["cable_label"] = decision["cable_label"]
        out_tasks.append(entry)

    # Segments som GPT inte returnerade någon match för alls
    for seg in segments:
        if seg.get("segment_id") not in seen_segment_ids:
            unmatched.append(
                {
                    "segment_id": seg.get("segment_id"),
                    "segment_text": seg.get("segment_text"),
                    "reason": "no_match_returned",
                }
            )

    total_time_minutes = sum(t.get("time_minutes_total", 0) for t in out_tasks)
    mapping_files = sorted({str(t.get("_mapping_file")) for t in all_tasks if t.get("_mapping_file")})

    interpretation: Dict[str, Any] = {
        "free_text": job_text,
        "tasks": out_tasks,
        "totals": {
            "tasks_count": len(out_tasks),
            "total_time_minutes": total_time_minutes,
            "total_time_hours": total_time_minutes / 60.0 if total_time_minutes else 0.0,
        },
        "meta": {
            "version": "1.0.0",
            "source": "gpt",
            "mapping_files": mapping_files,
            "min_confidence": threshold,
        },
        "missing_segments": [u["segment_text"] for u in unmatched if u.get("segment_text")],
        "clarifications": [u for u in unmatched if u.get("clarification_question")],
    }
    return interpretation, unmatched


@router.post("/gpt-to-quote-draft")
def gpt_to_quote_draft(payload: GPTToQuoteDraftRequest, session: Session = Depends(get_session)) -> Dict[str, Any]:
    job_text = (payload.job_text or "").strip()
    if not job_text:
        raise HTTPException(status_code=400, detail="job_text krävs")

    # 1) GPT workplan -> segments
    from src.services.ai_workplan import generate_workplan
    wp = generate_workplan(job_text=job_text, language=payload.language or "sv", context=None)
    if not isinstance(wp, dict):
        wp = {}
    from src.services.gpt_segment_match import segments_from_workplan
    segments = segments_from_workplan(wp)

    # 2) Kandidater + GPT task matching mot mappings/
    from src.services.task_library import load_all_tasks_from_mappings
    from src.services.gpt_segment_match import match_segments_against_tasks
    all_tasks = load_all_tasks_from_mappings()

    matches: List[Any] = []
    if segments:
        match_result = match_segments_against_tasks(segments, all_tasks)
        raw_matches = match_result.get("matches") if isinstance(match_result, dict) else None
        matches = raw_matches if isinstance(raw_matches, list) else []

    # 3) Interpretation i samma form som free-text-interpretern
    interpretation, unmatched = build_interpretation_from_gpt_matches(
        job_text=job_text,
        segments=segments,
        matches=matches,
        all_tasks=all_tasks,
        min_confidence=payload.min_confidence,
    )

    # 4) Hela offertmotorn (pris, ROT, markup, material) via override – inga egna lines
    draft_payload = QuoteDraftIn(
        customer_name=payload.customer_name or "Sandbox-kund",
        customer_email=payload.customer_email,
        job_summary=job_text,
        lines=[],
        apply_rot=payload.apply_rot,
        hourly_rate=payload.hourly_rate,
        markup_percent=payload.markup_percent,
        markup_scope=payload.markup_scope,
    )
    result = make_draft(payload=draft_payload, session=session, interpretation_override=interpretation)

    result["sandbox"] = True
    result["gpt_match"] = {
        "work_plan": wp.get("work_plan"),
        "assumptions": wp.get("assumptions"),
        "needs_clarification": wp.get("needs_clarification"),
        "segments": segments,
        "matches": matches,
        "unmatched_segments": unmatched,
        "clarifications": interpretation.get("clarifications") or [],
        "min_confidence": (interpretation.get("meta") or {}).get("min_confidence"),
    }
    return result
