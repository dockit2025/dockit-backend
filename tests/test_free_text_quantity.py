"""Fri text: decimalpunkt i segment och kabelarea som inte är mängd."""
from free_text_interpreter import _detect_quantity_from_context, _split_into_segments, interpret_free_text
from src.core.quantity import extract_qty
from src.server.services.quantity_extraction import extract_quantity_from_text_segment


def test_dot_between_digits_is_not_a_segment_break():
    assert _split_into_segments("dra exq 2.5") == ["dra exq 2.5"]
    assert _split_into_segments("dra exq 2.5. montera uttag") == ["dra exq 2.5", "montera uttag"]


def test_comma_between_digits_still_stays_together_and_sentence_comma_splits():
    assert _split_into_segments("dra exq 2,5") == ["dra exq 2,5"]
    assert _split_into_segments("dra exq 2,5, sen byt uttag") == ["dra exq 2,5", "sen byt uttag"]


def test_sentence_punctuation_still_splits():
    assert _split_into_segments("byt uttag. montera dimmer") == ["byt uttag", "montera dimmer"]
    assert _split_into_segments("klart!") == ["klart"]


def test_cable_cross_section_is_not_quantity():
    samples = [
        "dra exq 2,5",
        "dra exq 2.5",
        "dra exq 3g2,5",
        "dra exq 3G2.5",
        "dra exq 5g6",
        "kabel 1,5",
        "16 mm²",
        "3G2,5",
    ]
    for sample in samples:
        assert _detect_quantity_from_context(sample, sample) == 1.0, sample
        assert extract_quantity_from_text_segment(sample) == 1.0, sample
        qty, _unit, is_default = extract_qty(sample)
        assert is_default and qty == 1.0, sample


def test_real_quantity_still_wins_over_cable_size():
    text = "dra 25 meter exq 3g2,5"
    assert _detect_quantity_from_context(text, text) == 25.0
    assert extract_quantity_from_text_segment(text) == 25.0
    assert extract_qty(text) == (25.0, "meter", False)
    assert extract_quantity_from_text_segment("byta tre vägguttag") == 3.0
    assert extract_quantity_from_text_segment("6 st") == 6.0
    assert extract_qty("dra 12 meter kabel") == (12.0, "meter", False)


def test_quantity_between_verb_and_object_still_matches_and_is_captured():
    plain = interpret_free_text("Montera kronbrytare")
    with_number = interpret_free_text("Montera 4 kronbrytare")
    assert plain["tasks"][0]["task_id"] == "INSTALLERA-KRONBRYTARE"
    assert plain["tasks"][0]["quantity"] == 1.0
    assert with_number["tasks"][0]["task_id"] == "INSTALLERA-KRONBRYTARE"
    assert with_number["tasks"][0]["quantity"] == 4.0

    without = interpret_free_text("Montera apparatdosor")
    with_word = interpret_free_text("Montera fem apparatdosor")
    assert without["tasks"], without["missing_segments"]
    assert with_word["tasks"], with_word["missing_segments"]
    assert "APPARATDOSA" in without["tasks"][0]["task_id"].upper() or "dosa" in without["tasks"][0]["task_id"]
    assert with_word["tasks"][0]["task_id"] == without["tasks"][0]["task_id"]
    assert with_word["tasks"][0]["quantity"] == 5.0
    assert without["tasks"][0]["quantity"] == 1.0
