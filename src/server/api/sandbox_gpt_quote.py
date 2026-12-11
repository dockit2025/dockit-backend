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


class GPTToQuoteDraftRequest(BaseModel):
    job_text: str
    language: Optional[str] = "sv"
    customer_name: Optional[str] = None
    customer_email: Optional[str] = None
    apply_rot: bool = False
    hourly_rate: Optional[float] = None
    markup_percent: Optional[float] = None
    markup_scope: Optional[str] = None


router = APIRouter(
    prefix="/sandbox",
    tags=["sandbox"],
    dependencies=[Depends(verify_admin_key)],
)


def _segments_from_workplan(wp: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Plockar ut [{segment_id, segment_text}] ur ett generate_workplan-svar (som /sandbox/gpt-match-tasks)."""
    segments: List[Dict[str, Any]] = []
    wp_segments = wp.get("segments") or []
    if not isinstance(wp_segments, list):
        wp_segments = []
    for idx, item in enumerate(wp_segments, start=1):
        if isinstance(item, dict):
            sid = str(item.get("segment_id") or "").strip() or f"wp_{idx:03d}"
            stx = str(item.get("segment_text") or "").strip()
        else:
            sid = f"wp_{idx:03d}"
            stx = str(item or "").strip()
        if stx:
            segments.append({"segment_id": sid, "segment_text": stx})
    return segments


def build_interpretation_from_gpt_matches(
    *,
    job_text: str,
    segments: List[Dict[str, Any]],
    matches: List[Any],
    all_tasks: List[Dict[str, Any]],
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """
    Bygger samma interpretation-struktur som free_text_interpreter.interpret_free_text
    returnerar ({free_text, tasks, totals, meta, missing_segments}), men utifrån GPT-matchade
    segments. Returnerar (interpretation, unmatched).

    Tid per enhet (manuell eller ATL) och task-fälten byggs av
    free_text_interpreter._build_task_result så att tidslogiken inte dupliceras.
    Material skickas vidare orörda (ref, quantity_per_unit, ...); make_draft räknar
    quantity_per_unit x task-quantity själv, precis som för fri text.
    """
    # Privat helper återanvänds medvetet: den äger manuell/ATL-tidslogiken i interpreter-flödet.
    from free_text_interpreter import _build_task_result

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
            quantity = float(m.get("quantity"))
        except (TypeError, ValueError):
            quantity = 1.0
        if not math.isfinite(quantity) or quantity <= 0:
            quantity = 1.0

        entry = _build_task_result(task_def=task_def, matched_pattern="", text_segment=stx)
        per_unit = float(entry.get("time_minutes_per_unit") or 0.0)
        entry["matched_pattern"] = "gpt_match"
        entry["quantity"] = quantity
        entry["time_minutes_total"] = per_unit * quantity
        entry["segment_id"] = sid
        entry["match_source"] = "gpt"
        entry["confidence"] = m.get("confidence")
        entry["reason"] = m.get("reason")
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
        "meta": {"version": "1.0.0", "source": "gpt", "mapping_files": mapping_files},
        "missing_segments": [u["segment_text"] for u in unmatched if u.get("segment_text")],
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
    segments = _segments_from_workplan(wp)

    # 2) Kandidater + GPT task matching mot mappings/
    from src.services.task_library import load_all_tasks_from_mappings
    all_tasks = load_all_tasks_from_mappings()

    matches: List[Any] = []
    if segments:
        from src.services.task_candidates import build_candidates_by_segment
        from src.services.ai_task_matching import match_segments_to_tasks

        candidates_by_segment = build_candidates_by_segment(segments, all_tasks)
        match_result = match_segments_to_tasks(segments=segments, candidates_by_segment=candidates_by_segment)
        raw_matches = match_result.get("matches") if isinstance(match_result, dict) else None
        matches = raw_matches if isinstance(raw_matches, list) else []

    # 3) Interpretation i samma form som free-text-interpretern
    interpretation, unmatched = build_interpretation_from_gpt_matches(
        job_text=job_text,
        segments=segments,
        matches=matches,
        all_tasks=all_tasks,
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
    }
    return result
