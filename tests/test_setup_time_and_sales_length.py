"""
Setup-tid (en gång per uppgiftsrad) och försäljningslängd för kanal/list.

Ägarens värden 2026-12-11:
  automatsäkring och dvärgbrytare, byte och ny i befintlig central: 15 min + 5 min/st
  ny jordfelsbrytare: 30 min + 20 min/st
  byta jordfelsbrytare: 20 min + 15 min/st
  KANAL-PLAST: säljs i 2 m, arbetstid fortfarande per meter
"""
from __future__ import annotations

from typing import Any, Dict
from unittest.mock import patch

import pytest

from free_text_interpreter import (
    _propagate_same_distance_quantity,
    build_task_result,
    interpret_free_text,
)
from src.server.schemas.quote import QuoteDraftIn
from src.server.services.dockit_task_mapper import MatchedTask
from src.server.services.dockit_task_time_calc import compute_time_for_task
from src.services import quote_service
from src.services.quote_service import _build_material_lines_from_interpretation, make_draft
from src.services.task_library import load_all_tasks_from_mappings
from src.services.task_time import quantity_for_sales_length, total_task_minutes


def _task(task_id: str) -> Dict[str, Any]:
    matches = [t for t in load_all_tasks_from_mappings() if t.get("task_id") == task_id]
    assert len(matches) == 1, task_id
    return matches[0]


def _material(lines, ref: str) -> Dict[str, Any]:
    found = [line for line in lines if line.get("ref") == ref]
    assert len(found) == 1, ref
    return found[0]


# ---------------------------------------------------------------------------
# Formeln
# ---------------------------------------------------------------------------
def test_total_time_is_setup_plus_per_unit_and_setup_is_once():
    assert total_task_minutes(5, 1, 15) == pytest.approx(20)
    assert total_task_minutes(5, 5, 15) == pytest.approx(40)
    assert total_task_minutes(5, 10, 15) == pytest.approx(65)


def test_missing_or_invalid_setup_counts_as_zero():
    assert total_task_minutes(30, 3, None) == pytest.approx(90)
    assert total_task_minutes(30, 3, "") == pytest.approx(90)
    assert total_task_minutes(30, 3, "nej") == pytest.approx(90)
    assert total_task_minutes(30, 3, -5) == pytest.approx(90)


def test_setup_is_not_counted_when_quantity_is_not_positive():
    assert total_task_minutes(5, 0, 15) == 0
    assert total_task_minutes(5, -2, 15) == 0


def test_sales_length_rounds_meters_up_to_pieces():
    assert quantity_for_sales_length(9, 2) == (5.0, "st")
    assert quantity_for_sales_length(10, 2) == (5.0, "st")
    assert quantity_for_sales_length(2, 2) == (1.0, "st")
    assert quantity_for_sales_length(4, 2) == (2.0, "st")
    assert quantity_for_sales_length(2.0000000002, 2) == (1.0, "st")


def test_missing_sales_length_leaves_meters_unchanged():
    assert quantity_for_sales_length(9, None) == (9.0, None)
    assert quantity_for_sales_length(9, 0) == (9.0, None)
    assert quantity_for_sales_length(9, "två") == (9.0, None)


# ---------------------------------------------------------------------------
# Fri text: ägarens tider
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text, quantity, minutes",
    [
        ("byta en automatsäkring", 1, 20),
        ("byta 5 automatsäkringar", 5, 40),
        ("byta 10 automatsäkringar", 10, 65),
    ],
)
def test_circuit_breaker_time_from_free_text(text, quantity, minutes):
    result = interpret_free_text(text)
    tasks = result["tasks"]
    assert len(tasks) == 1
    task = tasks[0]
    assert task["task_id"] == "byta_automatsakringar"
    assert task["quantity"] == pytest.approx(quantity)
    assert task["time_minutes_per_unit"] == pytest.approx(5)
    assert task["time_minutes_setup"] == pytest.approx(15)
    assert task["time_minutes_total"] == pytest.approx(minutes)
    assert result["totals"]["total_time_minutes"] == pytest.approx(minutes)


@pytest.mark.parametrize(
    "text, task_id, quantity, minutes",
    [
        ("installera jordfelsbrytare", "installera_jordfelsbrytare", 1, 50),
        ("installera 2 jordfelsbrytare", "installera_jordfelsbrytare", 2, 70),
        ("byta jordfelsbrytare", "byta_jordfelsbrytare", 1, 35),
        ("byta 2 jordfelsbrytare", "byta_jordfelsbrytare", 2, 50),
    ],
)
def test_rcd_time_from_free_text(text, task_id, quantity, minutes):
    result = interpret_free_text(text)
    assert len(result["tasks"]) == 1
    task = result["tasks"][0]
    assert task["task_id"] == task_id
    assert task["quantity"] == pytest.approx(quantity)
    assert task["time_minutes_total"] == pytest.approx(minutes)


def test_same_distance_quantity_keeps_setup_once():
    tasks = _propagate_same_distance_quantity(
        [
            {
                "task_id": "forsta",
                "category": "ror_och_vp",
                "text_segment": "lägga 10 meter kabel i list",
                "quantity": 10,
                "time_minutes_per_unit": 5,
                "time_minutes_setup": 15,
                "time_minutes_total": 65,
            },
            {
                "task_id": "andra",
                "category": "ror_och_vp",
                "text_segment": "samma sträcka igen",
                "quantity": 1,
                "time_minutes_per_unit": 5,
                "time_minutes_setup": 15,
                "time_minutes_total": 20,
            },
        ]
    )
    assert tasks[1]["quantity"] == pytest.approx(10)
    assert tasks[1]["time_minutes_total"] == pytest.approx(65)


def test_build_task_result_without_setup_field_is_unchanged():
    task = build_task_result(
        {
            "task_id": "utan_setup",
            "label": "Utan setup",
            "time_source": "manual",
            "manual_time_minutes_per_unit": 30,
            "materials": [],
        },
        matched_pattern="vägguttag",
        text_segment="byta tre vägguttag",
    )
    assert task["quantity"] == pytest.approx(3)
    assert task["time_minutes_setup"] == 0
    assert task["time_minutes_total"] == pytest.approx(90)


def test_setup_is_skipped_when_detected_quantity_is_zero(monkeypatch):
    monkeypatch.setattr(
        "free_text_interpreter._detect_quantity_from_context",
        lambda *args, **kwargs: 0.0,
    )
    task = build_task_result(
        {
            "task_id": "med_setup",
            "label": "Med setup",
            "time_source": "manual",
            "manual_time_minutes_per_unit": 5,
            "manual_time_setup_minutes": 15,
            "materials": [],
        },
        matched_pattern="med setup",
        text_segment="med setup",
    )
    assert task["quantity"] == 0
    assert task["time_minutes_total"] == 0


# ---------------------------------------------------------------------------
# Kanal/list: material i hela längder, arbete per meter
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text, task_id, meters, labour_minutes",
    [
        ("lägga 9 meter kabel i list", "lagga_kabel_i_list", 9, 43.2),
        ("lägga 10 meter kabel i list", "lagga_kabel_i_list", 10, 48),
        ("dra 9m kabelkanal på vägg", "dra_kabelkanal_vagg", 9, 86.4),
        ("dra 10m kabelkanal på vägg", "dra_kabelkanal_vagg", 10, 96.0),
    ],
)
def test_trunking_labour_stays_per_metre_and_channel_is_sold_in_lengths(text, task_id, meters, labour_minutes):
    result = interpret_free_text(text)
    assert [t["task_id"] for t in result["tasks"]] == [task_id]
    task = result["tasks"][0]
    assert task["quantity"] == pytest.approx(meters)
    assert task["time_minutes_total"] == pytest.approx(labour_minutes)

    lines = _build_material_lines_from_interpretation({"tasks": [task]})
    channel = _material(lines, "KANAL-PLAST")
    cable = _material(lines, "EKLK-3G1.5")
    assert channel["qty"] == pytest.approx(5)
    assert channel["unit"] == "st"
    assert cable["qty"] == pytest.approx(meters)
    assert "unit" not in cable


def test_explicit_material_quantity_is_not_converted_by_sales_length():
    lines = _build_material_lines_from_interpretation(
        {
            "tasks": [
                {
                    "quantity": 9,
                    "materials": [
                        {"ref": "KANAL-PLAST", "quantity": 3, "sales_length_m": 2},
                    ],
                }
            ]
        }
    )
    assert lines[0]["qty"] == pytest.approx(3)
    assert "unit" not in lines[0]


def test_quote_draft_uses_breaker_time_and_trunking_pieces():
    breaker = interpret_free_text("byta 10 automatsäkringar")
    trunking = interpret_free_text("lägga 9 meter kabel i list")
    interpretation = {
        "free_text": "byta 10 automatsäkringar. lägga 9 meter kabel i list",
        "tasks": breaker["tasks"] + trunking["tasks"],
        "totals": {},
        "meta": {},
        "missing_segments": [],
    }
    payload = QuoteDraftIn(
        customer_name="Testkund",
        customer_email="test@example.com",
        job_summary=interpretation["free_text"],
        lines=[],
        apply_rot=False,
    )
    with patch.object(quote_service, "get_price", return_value=10.0):
        draft = make_draft(payload=payload, session=object(), interpretation_override=interpretation)

    work = {line["ref"]: line for line in draft["lines"] if line["kind"] == "work"}
    assert work["byta_automatsakringar"]["qty"] == pytest.approx(65 / 60)
    assert work["lagga_kabel_i_list"]["qty"] == pytest.approx(43.2 / 60)

    channel = _material(draft["lines"], "KANAL-PLAST")
    cable = _material(draft["lines"], "EKLK-3G1.5")
    assert channel["qty"] == pytest.approx(5)
    assert channel["unit"] == "st"
    assert cable["qty"] == pytest.approx(9)


# ---------------------------------------------------------------------------
# GPT-vägen räknar om tiden när antalet kommer från matchningen
# ---------------------------------------------------------------------------
def test_gpt_quantity_override_includes_setup_once():
    from src.server.api.sandbox_gpt_quote import build_interpretation_from_gpt_matches

    task = _task("byta_automatsakringar")
    interpretation, unmatched = build_interpretation_from_gpt_matches(
        job_text="byta 10 automatsäkringar",
        segments=[{"segment_id": "s1", "segment_text": "byta 10 automatsäkringar"}],
        matches=[
            {
                "segment_id": "s1",
                "segment_text": "byta 10 automatsäkringar",
                "matched_task_id": "byta_automatsakringar",
                "quantity": 10,
                "confidence": 0.95,
            }
        ],
        all_tasks=[task],
    )
    assert unmatched == []
    built = interpretation["tasks"][0]
    assert built["quantity"] == pytest.approx(10)
    assert built["time_minutes_total"] == pytest.approx(65)
    assert interpretation["totals"]["total_time_minutes"] == pytest.approx(65)


def test_gpt_trunking_keeps_metre_labour_and_piece_material():
    from src.server.api.sandbox_gpt_quote import build_interpretation_from_gpt_matches

    task = _task("lagga_kabel_i_list")
    interpretation, unmatched = build_interpretation_from_gpt_matches(
        job_text="lägga 10 meter kabel i list",
        segments=[{"segment_id": "s1", "segment_text": "lägga 10 meter kabel i list"}],
        matches=[
            {
                "segment_id": "s1",
                "segment_text": "lägga 10 meter kabel i list",
                "matched_task_id": "lagga_kabel_i_list",
                "quantity": 10,
                "confidence": 0.95,
            }
        ],
        all_tasks=[task],
    )
    assert unmatched == []
    built = interpretation["tasks"][0]
    assert built["time_minutes_total"] == pytest.approx(48)
    lines = _build_material_lines_from_interpretation(interpretation)
    assert _material(lines, "KANAL-PLAST")["qty"] == pytest.approx(5)
    assert _material(lines, "KANAL-PLAST")["unit"] == "st"
    assert _material(lines, "EKLK-3G1.5")["qty"] == pytest.approx(10)


# ---------------------------------------------------------------------------
# Material-läget har egna schabloner. Setup läggs på dem, utan att byta tid/enhet.
# Uppgifter som inte finns i schablonen får fortfarande ingen tid.
# ---------------------------------------------------------------------------
def test_material_draft_schablon_is_unchanged_without_setup():
    assert quote_service._estimate_task_time_minutes("lagga_kabel_i_list", 9) == pytest.approx(45)
    assert quote_service._estimate_task_time_minutes("lagga_kabel_i_list", 10) == pytest.approx(50)
    assert quote_service._estimate_task_time_minutes("dra_kabelkanal_vagg", 9) == pytest.approx(45)
    assert quote_service._estimate_task_time_minutes("dra_kabelkanal_vagg", 10) == pytest.approx(50)
    assert quote_service._estimate_task_time_minutes("byta_automatsakringar", 10) == 0


def test_material_draft_adds_mapping_setup_once(monkeypatch):
    monkeypatch.setattr(
        quote_service,
        "_setup_minutes_by_task_id",
        lambda: {"lagga_kabel_i_list": 15.0},
    )
    assert quote_service._estimate_task_time_minutes("lagga_kabel_i_list", 9) == pytest.approx(60)
    assert quote_service._estimate_task_time_minutes("lagga_kabel_i_list", 0) == 0


def test_legacy_time_calc_adds_setup_once_per_line():
    task = MatchedTask(
        task_id="byta_automatsakringar",
        label="Byta automatsäkringar",
        category=None,
        time_source="manual",
        manual_time_minutes_per_unit=5,
        manual_time_setup_minutes=15,
    )
    assert compute_time_for_task(task, quantity=10).time_h_total == pytest.approx(65 / 60)
    assert compute_time_for_task(task, quantity=0).time_h_total == 0

    without_setup = MatchedTask(
        task_id="utan",
        label="Utan",
        category=None,
        time_source="manual",
        manual_time_minutes_per_unit=30,
    )
    assert compute_time_for_task(without_setup, quantity=2).time_h_total == pytest.approx(1.0)


def test_new_breaker_in_existing_panel_is_separate_from_replacement():
    installed = interpret_free_text("montera två nya automater i centralen")
    assert [t["task_id"] for t in installed["tasks"]] == ["installera_ny_automat_i_central"]
    task = installed["tasks"][0]
    assert task["quantity"] == pytest.approx(2)
    assert task["time_minutes_per_unit"] == pytest.approx(5)
    assert task["time_minutes_setup"] == pytest.approx(15)
    assert task["time_minutes_total"] == pytest.approx(25)
    assert task.get("materials") in (None, [])

    replaced = interpret_free_text("byt en dvärgbrytare")
    assert [t["task_id"] for t in replaced["tasks"]] == ["byta_dvargbrytare"]
    one = replaced["tasks"][0]
    assert one["quantity"] == pytest.approx(1)
    assert one["time_minutes_total"] == pytest.approx(20)


def test_ny_automatsakring_pattern_belongs_to_the_new_task():
    replacement = _task("byta_dvargbrytare")
    assert "ny automatsäkring" not in replacement["patterns"]
    assert replacement["manual_time_minutes_per_unit"] == 5
    assert replacement["manual_time_setup_minutes"] == 15
    assert replacement["material_suggestions"] == ["dvärgbrytare"]
    assert "materials" not in replacement

    installed = _task("installera_ny_automat_i_central")
    assert "ny automatsäkring" in installed["patterns"]
    assert installed["manual_time_setup_minutes"] == 15
    assert installed["manual_time_minutes_per_unit"] == 5
    assert installed["material_suggestions"] == ["dvärgbrytare"]
    assert "materials" not in installed
    assert installed["_mapping_file"] == "felsokning_och_service.yaml"


def test_list_and_channel_stay_separate_by_size():
    small_phrases = [
        "ellist",
        "lägga ellist",
        "sätta upp ellist",
        "montera ellist",
        "fästlist",
        "minikanal",
        "dra i minikanal",
        "10 meter list",
        "16x16",
        "dra 16x16 kabelkanal",
    ]
    for text in small_phrases:
        tasks = interpret_free_text(text)["tasks"]
        assert [t["task_id"] for t in tasks] == ["lagga_kabel_i_list"], text

    listed = interpret_free_text("lägga 10 meter ellist")
    assert listed["tasks"][0]["time_source"] == "atl"
    assert listed["tasks"][0]["time_minutes_per_unit"] == pytest.approx(4.8)
    assert listed["tasks"][0]["time_minutes_total"] == pytest.approx(48)

    large_phrases = [
        "kabelkanal",
        "dra 10 meter kanal",
        "sätta kabelkanal på vägg",
    ]
    for text in large_phrases:
        tasks = interpret_free_text(text)["tasks"]
        assert [t["task_id"] for t in tasks] == ["dra_kabelkanal_vagg"], text

    channel = interpret_free_text("dra 10 meter kanal")
    assert channel["tasks"][0]["time_source"] == "atl"
    assert channel["tasks"][0]["time_minutes_per_unit"] == pytest.approx(9.6)
    assert channel["tasks"][0]["time_minutes_total"] == pytest.approx(96)


def test_list_and_channel_keep_same_material_refs_and_sales_length():
    for task_id in ("lagga_kabel_i_list", "dra_kabelkanal_vagg"):
        task = _task(task_id)
        refs = [m["ref"] for m in task["materials"]]
        assert refs == ["KANAL-PLAST", "EKLK-3G1.5"]
        channel = next(m for m in task["materials"] if m["ref"] == "KANAL-PLAST")
        cable_row = next(m for m in task["materials"] if m["ref"] == "EKLK-3G1.5")
        assert channel["sales_length_m"] == 2
        assert channel["quantity_per_unit"] == 1
        assert "sales_length_m" not in cable_row

    listed = _task("lagga_kabel_i_list")
    assert listed["time_source"] == "atl"
    assert listed["atl_refs"][0]["moment"] == (
        "Ellist/fästlist med eller utan lock på vägg/tak inkl. kapning"
    )
    assert listed["atl_refs"][0]["variant"] == 0
    assert listed["manual_time_minutes_per_unit"] == 4.8

    large = _task("dra_kabelkanal_vagg")
    assert large["atl_refs"][0]["moment"] == "Kanal – plast"
    assert large["atl_refs"][0]["variant"] == 0
