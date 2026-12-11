"""Spärrar på GPT-matchningen mot offertutkast, med riktiga segment från testerna."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.server.api.sandbox_gpt_quote import build_interpretation_from_gpt_matches
from src.services.gpt_segment_match import spoken_cable_designation
from src.services.task_candidates import build_candidates_by_segment
from src.services.task_library import load_all_tasks_from_mappings

FIXTURE = Path(__file__).parent / "fixtures" / "gpt_job_segments.json"


def _task(**kw):
    base = {
        "task_id": "demo",
        "label": "Demo",
        "time_source": "manual",
        "manual_time_minutes_per_unit": 30,
        "materials": [{"ref": "X", "description": "Sak", "quantity_per_unit": 1}],
        "default_unit": "st",
        "quantity_type": "per_unit",
    }
    base.update(kw)
    return base


def _match(segment, task_id="demo", quantity=1, confidence=0.95):
    return {
        "segment_id": "s1",
        "segment_text": segment,
        "matched_task_id": task_id,
        "quantity": quantity,
        "confidence": confidence,
        "needs_new_task": False,
    }


def _build(segment, task, quantity=1, confidence=0.95, job_text=None, segments=None):
    segs = segments or [{"segment_id": "s1", "segment_text": segment}]
    interp, unmatched = build_interpretation_from_gpt_matches(
        job_text=job_text if job_text is not None else segment,
        segments=segs,
        matches=[_match(segment, task["task_id"], quantity, confidence)],
        all_tasks=[task],
    )
    return interp, unmatched


def test_low_confidence_does_not_become_a_quote_line(monkeypatch):
    task = _task(task_id="byta_vagguttag", label="Byta vägguttag")
    interp, unmatched = _build("byta tre vägguttag", task, quantity=3, confidence=0.74)
    assert interp["tasks"] == []
    assert unmatched[0]["reason"] == "low_confidence"
    assert unmatched[0]["clarification_question"]

    accepted, none = _build("byta tre vägguttag", task, quantity=3, confidence=0.75)
    assert accepted["tasks"][0]["quantity"] == 3.0
    assert none == []

    monkeypatch.setenv("DOCKIT_GPT_MATCH_MIN_CONFIDENCE", "0.90")
    held, unmatched_env = _build("byta tre vägguttag", task, quantity=3, confidence=0.85)
    assert held["tasks"] == []
    assert unmatched_env[0]["reason"] == "low_confidence"
    assert held["meta"]["min_confidence"] == pytest.approx(0.9)


def test_quantity_is_taken_from_swedish_text_not_a_wrong_gpt_value():
    cases = [
        ("byta tre uttag", 1, 3.0),
        ("ett par spotar", 1, 2.0),
        ("dra 25 meter kabel", 1, 25.0),
        ("montera 6 st uttag", 2, 6.0),
    ]
    for segment, gpt_qty, expected in cases:
        unit = "m" if "meter" in segment or "kabel" in segment else "st"
        label = "Dra kabel" if unit == "m" else "Montera"
        task = _task(label=label, default_unit=unit, quantity_type="per_meter" if unit == "m" else "per_unit")
        interp, unmatched = _build(segment, task, quantity=gpt_qty)
        assert unmatched == [], segment
        assert interp["tasks"][0]["quantity"] == expected, segment
        assert interp["tasks"][0]["quantity_adjusted"] is True


def test_split_segments_do_not_each_inherit_the_total_count():
    """'fyra uttag' uppdelat i fyra segment ska inte bli 4+4+4+4."""
    job = "Installera fyra jordade dubbeluttag ovanför köksbänken."
    text = "Montera jordat dubbeluttag ovanför köksbänken"
    task = _task(task_id="installera_nytt_vagguttag", label="Installera nytt vägguttag")
    segs = [{"segment_id": f"s{i}", "segment_text": text} for i in range(4)]
    matches = []
    for i in range(4):
        item = _match(text, task["task_id"], 1, 0.95)
        item["segment_id"] = f"s{i}"
        matches.append(item)
    interp, unmatched = build_interpretation_from_gpt_matches(
        job_text=job, segments=segs, matches=matches, all_tasks=[task],
    )
    assert unmatched == []
    assert [t["quantity"] for t in interp["tasks"]] == [1.0, 1.0, 1.0, 1.0]


def test_job11_rewritten_one_meter_is_corrected_from_source_text():
    job = (
        "Jag behöver fyra Exxact dubbeluttag vita. "
        "Släng med 15 meter kabelkanal 16 gånger 16 och 25 meter EXQ en och en halv också."
    )
    kanal = "Montera kabelkanal 16x16 mm, 1 meter"
    exq = "Dra EXQ 1,5 mm² kabel, 1 meter"
    tasks = [
        _task(task_id="dra_kabelkanal_vagg", label="Dra kabelkanal på vägg", default_unit="m", quantity_type="per_meter", manual_time_minutes_per_unit=10),
        _task(task_id="dra_kabel_i_ror", label="Dra kabel i rör", default_unit="m", quantity_type="per_meter", manual_time_minutes_per_unit=4),
    ]
    segs = [
        {"segment_id": "k", "segment_text": kanal},
        {"segment_id": "e", "segment_text": exq},
    ]
    matches = [
        _match(kanal, "dra_kabelkanal_vagg", 1, 0.95),
        _match(exq, "dra_kabel_i_ror", 1, 0.8),
    ]
    matches[0]["segment_id"] = "k"
    matches[1]["segment_id"] = "e"
    interp, unmatched = build_interpretation_from_gpt_matches(
        job_text=job, segments=segs, matches=matches, all_tasks=tasks,
    )
    assert unmatched == []
    by_id = {t["task_id"]: t["quantity"] for t in interp["tasks"]}
    assert by_id["dra_kabelkanal_vagg"] == 15.0
    assert by_id["dra_kabel_i_ror"] == 25.0


def test_rulle_is_not_counted_as_meters_without_a_known_length():
    task = _task(task_id="dra_kabel_i_ror", label="Dra kabel i rör", default_unit="m", quantity_type="per_meter")
    interp, unmatched = _build("Dra tre rullar FK", task, quantity=3)
    assert interp["tasks"] == []
    assert unmatched[0]["reason"] == "unknown_unit_conversion"
    assert "rulle" in unmatched[0]["clarification_question"]

    known, none = _build("Dra en rulle FK på 100 meter", task, quantity=1)
    assert none == []
    assert known["tasks"][0]["quantity"] == 100.0


def test_pack_converts_when_size_is_known_and_flags_otherwise():
    task = _task(label="Montera", default_unit="st")
    hundred, none = _build("en hundrapack Wago", task, quantity=1)
    assert none == []
    assert hundred["tasks"][0]["quantity"] == 100.0

    fifty, none50 = _build("en femtiopack Wago", task, quantity=50)
    assert none50 == []
    assert fifty["tasks"][0]["quantity"] == 50.0

    unknown, unmatched = _build("ett paket klammer", task, quantity=1)
    assert unknown["tasks"] == []
    assert unmatched[0]["reason"] == "unknown_unit_conversion"


def test_explicit_hours_replace_default_task_time():
    task = _task(task_id="felsokning_utomhusbelysning", label="Felsökning utomhusbelysning", manual_time_minutes_per_unit=45)
    one_hour, _ = _build("en timmes felsökning", task, quantity=1)
    assert one_hour["tasks"][0]["time_minutes_total"] == 60.0
    assert one_hour["tasks"][0]["time_source"] == "explicit_text"

    two, _ = _build("2 timmar felsökning", task, quantity=1)
    assert two["tasks"][0]["time_minutes_total"] == 120.0

    half, _ = _build("halvtimme felsökning", task, quantity=1)
    assert half["tasks"][0]["time_minutes_total"] == 30.0

    job = (
        "Byt två trasiga vägguttag i köket, dra sex meter kabelkanal och installera ett extra uttag i hallen. "
        "Räkna även med en timmes felsökning av utomhusbelysningen."
    )
    segment = "Utför felsökning av utomhusbelysningen"
    from_job, unmatched = _build(segment, task, quantity=1, job_text=job)
    assert unmatched == []
    assert from_job["tasks"][0]["time_minutes_total"] == 60.0

    cable = _task(task_id="dra_kabelkanal_vagg", label="Dra kabelkanal på vägg", default_unit="m", quantity_type="per_meter", manual_time_minutes_per_unit=9)
    cable_line, _ = _build("Dra sex meter kabelkanal i hallen", cable, quantity=6, job_text=job)
    assert cable_line["tasks"][0]["time_source"] != "explicit_text"
    assert cable_line["tasks"][0]["time_minutes_total"] == pytest.approx(54.0)


def test_fk_colors_become_one_material_line_each():
    from unittest.mock import MagicMock, patch
    from src.server.schemas.quote import QuoteDraftIn
    from src.services import quote_service
    from src.services.quote_service import make_draft

    task = _task(
        task_id="dra_kabel_i_ror",
        label="Dra kabel i rör",
        default_unit="m",
        quantity_type="per_meter",
        manual_time_minutes_per_unit=4,
        materials=[{"ref": "EKLK-3G1.5", "description": "Kabel", "quantity_per_unit": 1}],
    )
    text = "30 meter FK brun, blå och gulgrön en och en halv"
    interp, unmatched = _build(text, task, quantity=30)
    assert unmatched == []
    assert interp["tasks"][0]["quantity"] == 30.0
    materials = interp["tasks"][0]["materials"]
    assert len(materials) == 3
    assert sum(item["quantity"] for item in materials) == 90.0
    assert {item["description"] for item in materials} == {
        "FK 1,5 mm² brun",
        "FK 1,5 mm² blå",
        "FK 1,5 mm² gulgrön",
    }

    with patch.object(quote_service, "get_price", return_value=10.0):
        draft = make_draft(
            payload=QuoteDraftIn(customer_name="Test", job_summary=text, lines=[], apply_rot=False),
            session=MagicMock(),
            interpretation_override=interp,
        )
    lines = [line for line in draft["lines"] if line["kind"] == "material"]
    assert len(lines) == 3
    assert sum(line["qty"] for line in lines) == 90.0


def test_spoken_cable_sizes_normalize_to_designation():
    assert spoken_cable_designation("EXQ en och en halv") == "3G1,5"
    assert spoken_cable_designation("EXQ en och en halva") == "3G1,5"
    assert spoken_cable_designation("ett och ett halvt") == "3G1,5"
    assert spoken_cable_designation("EXQ ett och ett halvt") == "3G1,5"
    assert spoken_cable_designation("två och en halv") == "3G2,5"
    assert spoken_cable_designation("30 meter FK brun, blå och gulgrön en och en halv") is None

    task = _task(label="Dra kabel", default_unit="m", quantity_type="per_meter")
    interp, unmatched = _build("25 meter EXQ en och en halv", task, quantity=1)
    assert unmatched == []
    assert interp["tasks"][0]["quantity"] == 25.0
    assert interp["tasks"][0]["cable_designation"] == "3G1,5"
    assert interp["tasks"][0]["materials"][0]["description"] == "EXQ 3G1,5"

    two, _ = _build("10 meter två och en halv", task, quantity=10)
    assert two["tasks"][0]["cable_designation"] == "3G2,5"
    assert two["tasks"][0]["cable_label"] == "3G2,5"


def test_missing_quantity_asks_instead_of_guessing():
    task = _task(label="Montera")
    for segment in ("lite ändskydd", "några klammer", "Montera ändskydd"):
        interp, unmatched = _build(segment, task, quantity=3, confidence=0.99)
        assert interp["tasks"] == [], segment
        assert unmatched[0]["reason"] == "missing_quantity", segment
        question = unmatched[0]["clarification_question"]
        assert "gissas inte" in question
        assert interp["clarifications"][0]["clarification_question"] == question


def test_candidate_lists_are_shorter_and_keep_previously_missed_tasks():
    tasks = load_all_tasks_from_mappings()
    jobs = json.loads(FIXTURE.read_text(encoding="utf-8"))
    segments = []
    for job in jobs:
        for index, text in enumerate(job["segments"], start=1):
            segments.append({"segment_id": f"j{job['job']}_{index}", "segment_text": text})
    # De tre som tidigare låg på plats 48–53.
    segments.extend([
        {"segment_id": "dim", "segment_text": "Installera tre dimmers"},
        {"segment_id": "uni", "segment_text": "Installera två universaldimmers"},
        {"segment_id": "trapp", "segment_text": "Installera två trappbrytare"},
        {"segment_id": "b16", "segment_text": "Installera två B16-säkringar"},
        {"segment_id": "dosa", "segment_text": "Montera fem apparatdosor"},
        {"segment_id": "kron", "segment_text": "Montera 4 kronbrytare"},
    ])
    chosen = build_candidates_by_segment(segments, tasks)
    sizes = [len(items) for items in chosen.values()]
    assert sizes
    assert max(sizes) <= 10
    assert sum(sizes) / len(sizes) < 8

    def ids(key):
        return [item["task_id"] for item in chosen[key]]

    assert "installera_dimmer" in ids("dim")
    assert "installera_dimmer" in ids("uni")
    assert "INSTALLERA-STROMBRYTARE-INFALLD" in ids("trapp")
    assert "byta_automatsakringar" in ids("b16")
    assert any("APPARATDOSA" in task_id or task_id == "montera_enkel_dosa" for task_id in ids("dosa"))
    assert "INSTALLERA-KRONBRYTARE" in ids("kron")
