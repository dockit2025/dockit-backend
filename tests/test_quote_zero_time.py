"""
Saknad eller nollställd arbetstid får inte bli timmar = mängd.

ATL-momentet "Kabeldragning i rör" finns inte i den kompilerade katalogen
som uppslaget läser. En sådan miss ska ge 0 h och time_missing, inte
tysta timmar (25 m → 25 h).
"""
from __future__ import annotations

from typing import Any, Dict
from unittest.mock import MagicMock, patch

import pytest

from free_text_interpreter import build_task_result
from src.server.schemas.quote import QuoteDraftIn
from src.services.atl_lookup import get_atl_time_minutes, lookup_time_minutes
from src.services.quote_service import DEFAULT_HOURLY_RATE, make_draft
from src.services.task_library import load_all_tasks_from_mappings


def _payload() -> QuoteDraftIn:
    return QuoteDraftIn(
        customer_name="Testkund",
        job_summary="Dra 25 meter kabel",
        lines=[],
        apply_rot=False,
    )


def _draft(task: Dict[str, Any]) -> Dict[str, Any]:
    with patch("src.services.quote_service.get_price", return_value=10.0):
        return make_draft(
            payload=_payload(),
            session=MagicMock(),
            interpretation_override={"tasks": [task], "totals": {"total_time_hours": 0.0}},
        )


def _work(task: Dict[str, Any]) -> Dict[str, Any]:
    lines = [line for line in _draft(task)["lines"] if line["kind"] == "work"]
    assert len(lines) == 1
    return lines[0]


def test_zero_minutes_stay_zero_hours_and_are_flagged():
    line = _work(
        {
            "task_id": "dra_kabel_i_ror",
            "label": "Dra kabel i rör",
            "text_segment": "Dra 25 meter kabel",
            "quantity": 25.0,
            "time_minutes_total": 0.0,
            "materials": [],
        }
    )
    assert line["qty"] == 0.0
    assert line["line_total_sek"] == 0.0
    assert line["time_missing"] is True
    assert line["unit_price_sek"] == DEFAULT_HOURLY_RATE
    assert line["line_total_sek"] != pytest.approx(25.0 * DEFAULT_HOURLY_RATE)


def test_missing_minutes_stay_zero_hours_and_are_flagged():
    line = _work(
        {
            "task_id": "dra_kabel_i_ror",
            "label": "Dra kabel i rör",
            "text_segment": "Dra 25 meter kabel",
            "quantity": 25.0,
            "materials": [],
        }
    )
    assert line["qty"] == 0.0
    assert line["line_total_sek"] == 0.0
    assert line["time_missing"] is True


def test_positive_minutes_become_hours_without_flag():
    line = _work(
        {
            "task_id": "byta_vagguttag",
            "label": "Byta vägguttag",
            "text_segment": "byta tre vägguttag",
            "quantity": 3.0,
            "time_minutes_total": 90.0,
            "materials": [],
        }
    )
    assert line["qty"] == pytest.approx(1.5)
    assert line["line_total_sek"] == pytest.approx(1.5 * DEFAULT_HOURLY_RATE)
    assert line["time_missing"] is False


def test_kabeldragning_i_ror_misses_compiled_atl_while_kanal_hits():
    # Namnet finns inte i knowledge/atl/compiled/atl_total.csv. Miss → None,
    # och wrappern som anroparna använder gör om det till 0.0 minuter.
    assert lookup_time_minutes("Kabeldragning i rör", 0) is None
    assert get_atl_time_minutes("Kabeldragning i rör", 0) == 0.0
    # Samma uppslag, unikt moment i katalogen: 0,16 h/m → 9,6 min.
    assert get_atl_time_minutes("Kanal – plast", 0) == pytest.approx(9.6)


def test_dra_kabel_i_ror_lookup_miss_does_not_price_meters_as_hours():
    tasks = {t["task_id"]: t for t in load_all_tasks_from_mappings()}
    entry = build_task_result(
        tasks["dra_kabel_i_ror"],
        matched_pattern="dra kabel i rör",
        text_segment="Dra 25 meter kabel",
    )
    assert entry["atl_moment"] == "Kabeldragning i rör"
    assert entry["atl_variant"] == 0
    assert entry["quantity"] == pytest.approx(25.0)
    assert entry["time_minutes_per_unit"] == 0.0
    assert entry["time_minutes_total"] == 0.0
    assert entry["time_missing"] is True

    line = _work(entry)
    assert line["qty"] == 0.0
    assert line["line_total_sek"] == 0.0
    assert line["time_missing"] is True
    draft = _draft(entry)
    assert draft["subtotal_sek"] == pytest.approx(
        sum(l["line_total_sek"] for l in draft["lines"])
    )
    assert all(l["line_total_sek"] == 0.0 or l["kind"] != "work" for l in draft["lines"])
    work_total = sum(l["line_total_sek"] for l in draft["lines"] if l["kind"] == "work")
    assert work_total == 0.0
