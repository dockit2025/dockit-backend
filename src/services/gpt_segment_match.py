"""
Delad segment- och kandidatlogik för /sandbox/gpt-match-tasks och
/sandbox/gpt-to-quote-draft.

Hjälparna gör samma anrop som de båda endpoints tidigare hade inline.
"""
from __future__ import annotations

from typing import Any, Dict, List


def segments_from_workplan(wp: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Plockar ut [{segment_id, segment_text}] ur ett generate_workplan-svar."""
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


def match_segments_against_tasks(
    segments: List[Dict[str, Any]],
    all_tasks: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Bygger kandidater och anropar GPT-matchningen. Returnerar råsvaret oförändrat."""
    from src.services.task_candidates import build_candidates_by_segment
    from src.services.ai_task_matching import match_segments_to_tasks

    candidates_by_segment = build_candidates_by_segment(segments, all_tasks)
    return match_segments_to_tasks(segments=segments, candidates_by_segment=candidates_by_segment)
