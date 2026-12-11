"""
Tester för:
  - make_draft(interpretation_override=...) i src/services/quote_service.py
  - POST /sandbox/gpt-to-quote-draft (src/server/api/sandbox_gpt_quote.py) med GPT-anrop mockade

Inga riktiga GPT-anrop och ingen DB används: AIClient-funktionerna patchas,
get_price patchas och endpoint-funktionen anropas direkt.
"""
from __future__ import annotations

from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest

from src.server.schemas.quote import QuoteDraftIn
from src.services import quote_service
from src.services.quote_service import DEFAULT_HOURLY_RATE, make_draft


# ---------------------------------------------------------------------------
# Hjälpare
# ---------------------------------------------------------------------------
def _payload(**kw: Any) -> QuoteDraftIn:
    base: Dict[str, Any] = dict(
        customer_name="Testkund",
        customer_email="test@example.com",
        job_summary="byta tre vägguttag",
        lines=[],
        apply_rot=False,
    )
    base.update(kw)
    return QuoteDraftIn(**base)


def _interpretation() -> Dict[str, Any]:
    return {
        "free_text": "byta tre vägguttag",
        "tasks": [
            {
                "task_id": "byta_vagguttag",
                "label": "Byta vägguttag",
                "text_segment": "byta tre vägguttag",
                "quantity": 3.0,
                "time_minutes_total": 90.0,
                "materials": [{"ref": "VEGGUTTAG", "description": "Vägguttag", "quantity_per_unit": 1}],
            }
        ],
        "totals": {"tasks_count": 1, "total_time_minutes": 90.0, "total_time_hours": 1.5},
        "meta": {},
        "missing_segments": [],
    }


@pytest.fixture(autouse=True)
def _no_gpt_cleaning(monkeypatch):
    monkeypatch.delenv("DOCKIT_ENABLE_GPT_CLEANING", raising=False)


@pytest.fixture()
def fixed_price():
    with patch.object(quote_service, "get_price", return_value=10.0) as p:
        yield p


# ---------------------------------------------------------------------------
# make_draft: med / utan interpretation_override
# ---------------------------------------------------------------------------
def test_make_draft_with_override_does_not_call_interpreter(fixed_price):
    with patch.object(quote_service, "interpret_free_text") as interp:
        result = make_draft(payload=_payload(), session=MagicMock(), interpretation_override=_interpretation())

    interp.assert_not_called()

    work = [l for l in result["lines"] if l["kind"] == "work"]
    material = [l for l in result["lines"] if l["kind"] == "material"]
    assert len(work) == 1 and len(material) == 1

    # 90 min = 1,5 h x default-timpris
    assert work[0]["qty"] == pytest.approx(1.5)
    assert work[0]["unit_price_sek"] == DEFAULT_HOURLY_RATE
    # quantity_per_unit (1) x task quantity (3), pris via get_price
    assert material[0]["qty"] == pytest.approx(3.0)
    assert material[0]["unit_price_sek"] == 10.0

    assert result["interpreted_work_hours"] == pytest.approx(1.5)
    assert result["interpretation"]["tasks"][0]["task_id"] == "byta_vagguttag"
    assert result["subtotal_sek"] == pytest.approx(1.5 * DEFAULT_HOURLY_RATE + 3 * 10.0)


def test_make_draft_override_uses_markup_rot_and_hourly_rate(fixed_price):
    payload = _payload(apply_rot=True, hourly_rate=500.0, markup_percent=10.0, markup_scope="material")
    result = make_draft(payload=payload, session=MagicMock(), interpretation_override=_interpretation())

    assert result["hourly_rate_sek"] == 500.0
    assert "rot_summary" in result
    assert result["rot_discount_sek"] > 0


def test_make_draft_without_override_still_calls_interpreter(fixed_price):
    with patch.object(quote_service, "interpret_free_text", return_value=_interpretation()) as interp:
        result = make_draft(payload=_payload(), session=MagicMock())

    interp.assert_called_once_with("byta tre vägguttag")
    assert result["interpretation"]["tasks"][0]["task_id"] == "byta_vagguttag"


def test_make_draft_override_none_is_identical_to_omitted(fixed_price):
    with patch.object(quote_service, "interpret_free_text", return_value=_interpretation()):
        omitted = make_draft(payload=_payload(), session=MagicMock())
        explicit_none = make_draft(payload=_payload(), session=MagicMock(), interpretation_override=None)

    assert omitted == explicit_none


def test_make_draft_override_empty_dict_is_respected(fixed_price):
    # En tom (men inte None) interpretation ska användas som den är – interpretern får inte anropas.
    with patch.object(quote_service, "interpret_free_text") as interp:
        result = make_draft(payload=_payload(), session=MagicMock(), interpretation_override={"tasks": []})

    interp.assert_not_called()
    assert result["lines"] == []


def test_make_draft_without_text_and_override_returns_no_lines(fixed_price):
    with patch.object(quote_service, "interpret_free_text") as interp:
        result = make_draft(payload=_payload(job_summary="  "), session=MagicMock())

    interp.assert_not_called()
    assert result["lines"] == []
    assert "interpretation" not in result


# ---------------------------------------------------------------------------
# /sandbox/gpt-to-quote-draft (GPT mockat)
# ---------------------------------------------------------------------------
def _fake_tasks() -> List[Dict[str, Any]]:
    return [
        {
            "task_id": "byta_vagguttag",
            "label": "Byta vägguttag",
            "category": "brytare_och_uttag",
            "patterns": ["byta vägguttag"],
            "time_source": "manual",
            "manual_time_minutes_per_unit": 30,
            "materials": [{"ref": "VEGGUTTAG", "description": "Vägguttag", "quantity_per_unit": 1}],
            "_mapping_file": "brytare_och_uttag.yaml",
        },
        {
            "task_id": "dra_kabel_per_meter",
            "label": "Dra kabel",
            "category": "ror_och_vp",
            "patterns": ["dra kabel"],
            "time_source": "atl",
            "atl_moment": "M1",
            "atl_variant": 2,
            "manual_time_minutes_per_unit": 99,  # ska skrivas över av ATL
            "materials": [{"ref": "KABEL-3G1.5", "description": "Kabel 3G1,5", "quantity_per_unit": 1.1}],
            "_mapping_file": "ror_och_vp.yaml",
        },
    ]


WORKPLAN = {
    "work_plan": [{"step_id": "wp_001", "description": "Byt uttag"}],
    "segments": [
        {"segment_id": "seg_001", "segment_text": "byta 3 vägguttag"},
        {"segment_id": "seg_002", "segment_text": "dra 10 meter kabel"},
        {"segment_id": "seg_003", "segment_text": "fixa något konstigt"},
        {"segment_id": "seg_004", "segment_text": "byta lampa"},
    ],
    "assumptions": [],
    "needs_clarification": [],
}

MATCHES = {
    "matches": [
        {"segment_id": "seg_001", "segment_text": "byta 3 vägguttag", "matched_task_id": "byta_vagguttag",
         "quantity": 3, "confidence": 0.95, "needs_new_task": False, "reason": "tydlig"},
        {"segment_id": "seg_002", "segment_text": "dra 10 meter kabel", "matched_task_id": "dra_kabel_per_meter",
         "quantity": 10, "confidence": 0.9, "needs_new_task": False, "reason": "meter"},
        {"segment_id": "seg_003", "segment_text": "fixa något konstigt", "matched_task_id": "",
         "quantity": 1, "confidence": 0.2, "needs_new_task": True, "reason": "osäker"},
        # seg_004 saknas helt i GPT-svaret
    ]
}


def _run_endpoint(matches: Dict[str, Any] = MATCHES, request_kw: Dict[str, Any] | None = None):
    from src.server.api import sandbox_gpt_quote as mod

    req = mod.GPTToQuoteDraftRequest(job_text="byta 3 vägguttag, dra 10 meter kabel ...", **(request_kw or {}))
    with patch("src.services.ai_workplan.generate_workplan", return_value=WORKPLAN) as wp, \
         patch("src.services.task_library.load_all_tasks_from_mappings", return_value=_fake_tasks()), \
         patch("src.services.task_candidates.build_candidates_by_segment", return_value={}) as cands, \
         patch("src.services.ai_task_matching.match_segments_to_tasks", return_value=matches) as match, \
         patch("free_text_interpreter.get_atl_time_minutes", return_value=12.5), \
         patch("free_text_interpreter.get_atl_variant_options", return_value=[]), \
         patch.object(quote_service, "get_price", return_value=10.0):
        result = mod.gpt_to_quote_draft(payload=req, session=MagicMock())
    return result, wp, cands, match


def test_route_is_registered_under_sandbox_prefix():
    from src.server.api import sandbox_gpt_quote as mod

    assert any(
        getattr(r, "path", None) == "/sandbox/gpt-to-quote-draft" and "POST" in getattr(r, "methods", set())
        for r in mod.router.routes
    )


def test_gpt_to_quote_draft_builds_full_draft():
    result, wp, cands, match = _run_endpoint()

    wp.assert_called_once()
    assert wp.call_args.kwargs["job_text"].startswith("byta 3 vägguttag")
    match.assert_called_once()
    assert [s["segment_id"] for s in match.call_args.kwargs["segments"]] == ["seg_001", "seg_002", "seg_003", "seg_004"]

    interp = result["interpretation"]
    tasks = {t["task_id"]: t for t in interp["tasks"]}
    assert set(tasks) == {"byta_vagguttag", "dra_kabel_per_meter"}

    # manuell tid: 30 min x 3
    assert tasks["byta_vagguttag"]["quantity"] == 3.0
    assert tasks["byta_vagguttag"]["time_minutes_total"] == pytest.approx(90.0)
    # ATL-tid: 12,5 min/enhet x 10 (inte de manuella 99)
    assert tasks["dra_kabel_per_meter"]["time_source"] == "atl"
    assert tasks["dra_kabel_per_meter"]["time_minutes_total"] == pytest.approx(125.0)

    assert interp["totals"]["total_time_minutes"] == pytest.approx(215.0)
    assert result["interpreted_work_hours"] == pytest.approx(215.0 / 60.0)

    # Offertmotorn har körts: arbetsrader + materialrader (quantity_per_unit x quantity)
    work = [l for l in result["lines"] if l["kind"] == "work"]
    material = {l["ref"]: l for l in result["lines"] if l["kind"] == "material"}
    assert len(work) == 2
    assert material["VEGGUTTAG"]["qty"] == pytest.approx(3.0)
    assert material["KABEL-3G1.5"]["qty"] == pytest.approx(11.0)
    assert result["subtotal_sek"] > 0
    assert result["sandbox"] is True


def test_gpt_to_quote_draft_reports_unmatched_instead_of_failing():
    result, *_ = _run_endpoint()

    unmatched = {u["segment_id"]: u for u in result["gpt_match"]["unmatched_segments"]}
    assert set(unmatched) == {"seg_003", "seg_004"}
    assert unmatched["seg_003"]["reason"] == "needs_new_task"
    assert unmatched["seg_004"]["reason"] == "no_match_returned"
    assert set(result["interpretation"]["missing_segments"]) == {"fixa något konstigt", "byta lampa"}


def test_gpt_to_quote_draft_treats_invented_task_id_as_unmatched():
    matches = {"matches": [
        {"segment_id": "seg_001", "segment_text": "byta 3 vägguttag", "matched_task_id": "finns_inte",
         "quantity": 3, "confidence": 0.9, "needs_new_task": False},
    ]}
    result, *_ = _run_endpoint(matches)

    assert result["interpretation"]["tasks"] == []
    reasons = {u["segment_id"]: u["reason"] for u in result["gpt_match"]["unmatched_segments"]}
    assert reasons["seg_001"] == "unknown_task_id"
    assert result["lines"] == []


def test_gpt_to_quote_draft_bad_quantity_is_not_guessed():
    # "många" och en text utan antal får inte bli quantity 1.
    from src.server.api.sandbox_gpt_quote import build_interpretation_from_gpt_matches

    task = {
        "task_id": "byta_vagguttag",
        "label": "Byta vägguttag",
        "time_source": "manual",
        "manual_time_minutes_per_unit": 30,
        "materials": [],
    }
    interpretation, unmatched = build_interpretation_from_gpt_matches(
        job_text="byta vägguttag",
        segments=[{"segment_id": "seg_001", "segment_text": "byta vägguttag"}],
        matches=[{
            "segment_id": "seg_001",
            "segment_text": "byta vägguttag",
            "matched_task_id": "byta_vagguttag",
            "quantity": "många",
            "confidence": 0.9,
            "needs_new_task": False,
        }],
        all_tasks=[task],
    )
    assert interpretation["tasks"] == []
    assert unmatched[0]["reason"] == "missing_quantity"
    assert unmatched[0]["clarification_question"]


def test_gpt_to_quote_draft_calls_make_draft_with_override_and_empty_lines():
    from src.server.api import sandbox_gpt_quote as mod

    fake_draft: Dict[str, Any] = {"lines": [], "total_sek": 0.0}
    req = mod.GPTToQuoteDraftRequest(job_text="byta 3 vägguttag", apply_rot=True, hourly_rate=650.0)
    session = MagicMock()
    with patch("src.services.ai_workplan.generate_workplan", return_value=WORKPLAN), \
         patch("src.services.task_library.load_all_tasks_from_mappings", return_value=_fake_tasks()), \
         patch("src.services.task_candidates.build_candidates_by_segment", return_value={}), \
         patch("src.services.ai_task_matching.match_segments_to_tasks", return_value=MATCHES), \
         patch("free_text_interpreter.get_atl_time_minutes", return_value=12.5), \
         patch("free_text_interpreter.get_atl_variant_options", return_value=[]), \
         patch.object(mod, "make_draft", return_value=fake_draft) as md:
        out = mod.gpt_to_quote_draft(payload=req, session=session)

    md.assert_called_once()
    kwargs = md.call_args.kwargs
    assert kwargs["session"] is session
    assert kwargs["payload"].lines == []
    assert kwargs["payload"].apply_rot is True
    assert kwargs["payload"].hourly_rate == 650.0
    assert kwargs["interpretation_override"]["tasks"][0]["task_id"] == "byta_vagguttag"
    assert "_unmatched" not in kwargs["interpretation_override"]
    assert out is fake_draft and out["sandbox"] is True


def test_gpt_to_quote_draft_requires_job_text():
    from fastapi import HTTPException
    from src.server.api import sandbox_gpt_quote as mod

    with pytest.raises(HTTPException) as exc:
        mod.gpt_to_quote_draft(payload=mod.GPTToQuoteDraftRequest(job_text="   "), session=MagicMock())
    assert exc.value.status_code == 400


def test_gpt_match_tasks_keeps_workplan_segment_ids_and_unmatched_shape():
    """Befintlig /sandbox/gpt-match-tasks ska bete sig likadant efter den delade hjälparen."""
    from fastapi import HTTPException
    from src.server.api.sandbox import GPTMatchTasksRequest, gpt_match_tasks

    wp = {
        "segments": [
            {"segment_id": "seg_001", "segment_text": "byta uttag"},
            "dra kabel",
            {"segment_id": "", "segment_text": "   "},
            {"segment_text": "montera dosa"},
        ]
    }
    matches = {
        "matches": [
            {"segment_id": "seg_001", "segment_text": "byta uttag", "matched_task_id": "byta_vagguttag", "needs_new_task": False},
            {"segment_id": "wp_004", "segment_text": "montera dosa", "matched_task_id": "", "needs_new_task": True},
        ]
    }
    with patch("src.services.ai_workplan.generate_workplan", return_value=wp) as gen, \
         patch("src.services.task_library.load_all_tasks_from_mappings", return_value=[]) as load_tasks, \
         patch("src.services.task_candidates.build_candidates_by_segment", return_value={}) as cands, \
         patch("src.services.ai_task_matching.match_segments_to_tasks", return_value=matches) as match:
        result = gpt_match_tasks(GPTMatchTasksRequest(job_text="  byt uttag  "))

    gen.assert_called_once_with(job_text="byt uttag", language="sv", context=None)
    load_tasks.assert_called_once()
    sent = match.call_args.kwargs["segments"]
    assert sent == [
        {"segment_id": "seg_001", "segment_text": "byta uttag"},
        {"segment_id": "wp_002", "segment_text": "dra kabel"},
        {"segment_id": "wp_004", "segment_text": "montera dosa"},
    ]
    assert cands.call_args.args[0] == sent
    assert result["matches"] == matches["matches"]
    assert result["unmatched_segments"] == [
        {"segment_id": "wp_004", "segment_text": "montera dosa"},
    ]

    with patch("src.services.ai_workplan.generate_workplan") as gen2, \
         patch("src.services.ai_task_matching.match_segments_to_tasks", return_value={"matches": []}) as match2:
        explicit = gpt_match_tasks(GPTMatchTasksRequest(job_text="ignoreras", segments=["  ", "byta uttag"]))
    gen2.assert_not_called()
    assert match2.call_args.kwargs["segments"] == [{"segment_id": "ui_002", "segment_text": "byta uttag"}]
    assert explicit["unmatched_segments"] == []

    with patch("src.services.ai_workplan.generate_workplan", return_value={"segments": []}), \
         patch("src.services.ai_task_matching.match_segments_to_tasks") as match3:
        empty = gpt_match_tasks(GPTMatchTasksRequest(job_text="tomt"))
    match3.assert_not_called()
    assert empty == {"matches": [], "unmatched_segments": [], "note": "Inga segments att matcha."}

    with pytest.raises(HTTPException) as exc:
        gpt_match_tasks(GPTMatchTasksRequest())
    assert exc.value.status_code == 400
