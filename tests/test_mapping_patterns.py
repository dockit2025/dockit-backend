# tests/test_mapping_patterns.py
"""
Regressionstest för mappings/*.yaml: realistiska formuleringar från elektriker
ska ge rätt task via den riktiga matchern (free_text_interpreter.interpret_free_text).

Lägg gärna till nya fraser i CASES när ett pattern justeras.
Kör:  pytest tests/test_mapping_patterns.py -q
"""
import re

import pytest

from free_text_interpreter import interpret_free_text
from src.services.task_library import load_all_tasks_from_mappings

# (fri text, förväntade task_id i ordning)
CASES = [
    # Belysning
    ("sätta upp 6 spotar i köket", ["INSTALLERA-SPOTLIGHT-TAK"]),
    ("montera spotar i hallen", ["INSTALLERA-SPOTLIGHT-TAK"]),
    ("installera downlights i köket", ["installera_infallda_spotlights"]),
    ("sätta in downlights i vardagsrummet", ["installera_infallda_spotlights"]),
    ("montera spotar i badrummet", ["installera_downlights_badrum"]),
    ("sätta upp 4 spotar i badrummet", ["installera_downlights_badrum"]),
    ("byta taklampa i hallen", ["MONTERA-TAKLAMPA"]),
    ("montera en taklampa i sovrummet", ["MONTERA-TAKLAMPA"]),
    ("byta glödlampa i hallen", ["BYTA-LJUSKALLA"]),
    ("byta lysrör i garaget", ["BYTA-LJUSKALLA"]),
    ("byta driver till spotarna", ["BYTA-DRIVDON-BELYSNING"]),
    ("dra kabel i mark till garaget", ["DRA-KABEL-UTEBELYSNING-I-MARK"]),
    ("dra kabel i mark 20 meter", ["DRA-KABEL-UTEBELYSNING-I-MARK"]),
    # Brytare och uttag
    ("byta två uttag i vardagsrummet", ["byta_vagguttag"]),
    ("byta tre vägguttag i köket", ["byta_vagguttag"]),
    ("installera ett nytt uttag i garaget", ["installera_nytt_vagguttag"]),
    ("flytta ett uttag i hallen", ["flytta_vagguttag"]),
    ("flytta uttaget i badrummet", ["flytta_uttag_badrum"]),
    ("byta strömbrytare i hallen", ["byta_strombrytare"]),
    ("byta brytare till dimmer", ["installera_dimmer"]),
    ("installera en dimmer i vardagsrummet", ["installera_dimmer"]),
    ("installera strömbrytare i hallen", ["INSTALLERA-STROMBRYTARE-INFALLD"]),
    ("montera strömbrytare i garaget", ["INSTALLERA-STROMBRYTARE-INFALLD"]),
    ("installera plejd i hallen", ["INSTALLERA-PLEJD-PUCK"]),
    ("sätta in plejd puck i vardagsrummet", ["INSTALLERA-PLEJD-PUCK"]),
    ("sätta in apparatdosa i vägg", ["INSTALLERA-APPARATDOSA-INFALLT"]),
    # Central och säkringar
    ("byta propp till dvärgbrytare", ["byta_dvargbrytare"]),
    ("byta proppar till dvärgbrytare i centralen", ["byta_dvargbrytare"]),
    ("byta dvärgbrytare", ["byta_dvargbrytare"]),
    ("byta automatsäkringar i centralen", ["byta_automatsakringar"]),
    ("märka upp centralen", ["byta_automatsakringar"]),
    ("installera jordfelsbrytare i centralen", ["installera_jordfelsbrytare"]),
    ("byta jfb", ["byta_jordfelsbrytare"]),
    # Kök, badrum, övrigt
    ("byta spis", ["byta_spis_ugn"]),
    ("byta ut spisen i köket", ["byta_spis_ugn"]),
    ("byta spisfläkt", ["installera_koksflakt"]),
    ("installera diskmaskin", ["installera_diskmaskin"]),
    ("montera rakapparatuttag i badrummet", ["installera_rakapparatuttag"]),
    ("byta trasig dosa i hallen", ["montera_enkel_dosa"]),
    ("byta skymningsrelä", ["byta_skymningsrelä"]),
    ("byte av skymningsrelä på garaget", ["byta_skymningsrelä"]),
    ("installera uttag med timer", ["montera_timer_uttag"]),
    ("installera laddbox", ["installera_laddbox"]),
    ("installera brandvarnare i hallen", ["installera_brandvarnare"]),
    # Nätverk
    ("installera rj45 uttag i kontoret", ["installera_rj45_uttag"]),
    ("installera nätverksuttag cat6 i kontoret", ["installera_rj45_uttag"]),
    ("dra nätverkskabel till kontoret", ["installera_ny_natverkskabel"]),
    ("montera infällt nätverksuttag i väggen", ["INSTALLERA-NATVERKSUTTAG-INFALLT"]),
    # Rör
    ("dra vp-rör utanpå vägg", ["dra_vp_ror_utanpa_vagg"]),
    ("dra flexrör i tak", ["dra_flexror_tak"]),
    # Felsökning
    ("jordfelsbrytaren löser ut", ["felsokning_jordfelsbrytare"]),
    # Flera moment i samma text
    (
        "byta tre vägguttag i vardagsrummet, byta en strömbrytare och installera en dimmer",
        ["byta_vagguttag", "byta_strombrytare", "installera_dimmer"],
    ),
    (
        "sätta upp 3 spotar i köket och byta propp till dvärgbrytare",
        ["INSTALLERA-SPOTLIGHT-TAK", "byta_dvargbrytare"],
    ),
]

# (fri text, förväntat antal i första tasken)
QUANTITY_CASES = [
    ("sätta upp 6 spotar i köket", 6),
    ("byta två uttag i vardagsrummet", 2),
    ("dra kabel i mark 20 meter", 20),
]

# Tasks som med avsikt har färre än 3 patterns (rena testmoment)
FEW_PATTERNS_ALLOWED = {"atl_test_infallda_ror"}


def _task_ids(text):
    return [t["task_id"] for t in interpret_free_text(text)["tasks"]]


@pytest.mark.parametrize("text,expected", CASES, ids=[c[0] for c in CASES])
def test_phrase_matches_expected_task(text, expected):
    assert _task_ids(text) == expected


@pytest.mark.parametrize("text,qty", QUANTITY_CASES, ids=[c[0] for c in QUANTITY_CASES])
def test_quantity_detected(text, qty):
    tasks = interpret_free_text(text)["tasks"]
    assert tasks and tasks[0]["quantity"] == qty


def test_mappings_have_no_formatting_leftovers():
    """Fångar skräprader som hamnat i patterns/notes (t.ex. '- ' eller olöst parentes)."""
    problems = []
    for t in load_all_tasks_from_mappings():
        tid = t.get("task_id")
        for p in t.get("patterns") or []:
            if not isinstance(p, str) or not p.strip():
                problems.append((tid, "icke-sträng/tomt pattern", p))
            elif re.search(r"\s-\s|\(\s*$|\s{3,}", p):
                problems.append((tid, "misstänkt pattern", p))
        notes = t.get("notes")
        if isinstance(notes, str) and re.search(r"(^|\s)- \S", notes):
            problems.append((tid, "pattern-rad fastnat i notes", notes[-80:]))
    assert not problems, problems


def test_tasks_have_at_least_three_patterns():
    few = [
        (t.get("task_id"), len(t.get("patterns") or []))
        for t in load_all_tasks_from_mappings()
        if len(t.get("patterns") or []) < 3 and t.get("task_id") not in FEW_PATTERNS_ALLOWED
    ]
    assert not few, few
