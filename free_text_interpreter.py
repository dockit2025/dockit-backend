# RUNTIME: /sandbox/interpret
# Active path: src/server/api/sandbox.py -> src/services/quote_service.make_draft() -> interpret_free_text()
# This file is part of the current runtime matching engine (mappings/*.yaml).
# Other loaders exist for sandbox GPT matching; see documentation/runtime_map.md.
import re
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from src.services.atl_lookup import get_atl_time_minutes, get_atl_variant_options
from src.services.task_library import load_all_tasks_from_mappings as load_all_tasks_from_mappings_shared
from src.services.task_time import as_non_negative_float, total_task_minutes


# ---------------------------------------------------------
# Hjälpdata
# ---------------------------------------------------------

SWEDISH_NUMBER_WORDS = {
    "en": 1,
    "ett": 1,
    "ena": 1,
    "ettan": 1,
    "två": 2,
    "tva": 2,
    "tre": 3,
    "fyra": 4,
    "fem": 5,
    "sex": 6,
    "sju": 7,
    "åtta": 8,
    "atta": 8,
    "nio": 9,
    "tio": 10,
}


ROOT = Path(__file__).resolve().parent
LOG_DIR = ROOT / "knowledge" / "logs"
BROKEN_MAP_LOG = LOG_DIR / "broken_material_refs.jsonl"
MISSING_TASK_SEGMENTS_LOG = LOG_DIR / "missing_task_segments.jsonl"


def _ensure_log_dir() -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass


def _log_unmatched_segment(segment: str) -> None:
    clean = (segment or "").strip()
    if not clean:
        return

    _ensure_log_dir()
    event = {
        "ts": datetime.utcnow().isoformat() + "Z",
        "type": "missing_task_segment",
        "segment": clean,
    }

    try:
        with MISSING_TASK_SEGMENTS_LOG.open("a", encoding="utf-8") as f:
            json.dump(event, f, ensure_ascii=False)
            f.write("\n")
    except Exception:
        pass


# ---------------------------------------------------------
# Ladda tasks från mappings/
# ---------------------------------------------------------


def _load_all_tasks_from_mappings() -> List[Dict[str, Any]]:
    """
    Wrapper: använd gemensam loader i src/services/task_library.py
    så runtime och sandbox använder samma mapping-loader.
    """
    return load_all_tasks_from_mappings_shared()
def _collect_mapping_filenames() -> List[str]:
    mappings_dir = ROOT / "mappings"
    if not mappings_dir.exists():
        return []
    return sorted([p.name for p in mappings_dir.glob("*.yaml")])


# ---------------------------------------------------------
# Enkel patternmatchning (DETERMINISTISK)
# ---------------------------------------------------------


_INFLECT_SUFFIXES = ("orna", "arna", "erna", "or", "ar", "er", "en", "na", "s", "a")


def _stem_token(word: str) -> str:
    for suffix in _INFLECT_SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def _stem_phrase(text: str) -> str:
    return " ".join(_stem_token(word) for word in re.findall(r"[a-zåäö0-9]+", (text or "").lower()))


def _pattern_text_for_match(text: str) -> str:
    """Antal mellan verb och objekt ska inte blockera mönstret."""
    from src.services.gpt_segment_match import strip_quantity_tokens

    return strip_quantity_tokens(text or "")


def _pattern_match_score(text: str, pattern: str) -> int:
    """
    Matchstyrka:
      2 = direkt substring (antal är borttaget, böjningar jämnas ut)
      1 = alla ord i rätt ordning inom MAX_SPAN_CHARS
      0 = ingen match
    """
    text_l = _pattern_text_for_match(text)
    patt_l = (pattern or "").strip().lower()
    if not patt_l or not text_l:
        return 0

    if patt_l in text_l:
        return 2

    text_stem = _stem_phrase(text_l)
    patt_stem = _stem_phrase(patt_l)
    if patt_stem and patt_stem in text_stem:
        return 2

    words = re.findall(r"[a-zåäö0-9]+", patt_l)
    if not words:
        return 0

    idx = 0
    first_pos = None
    last_pos = None

    for word in words:
        found = None
        for match in re.finditer(r"[a-zåäö0-9]+", text_l[idx:]):
            token = match.group(0)
            if token == word or (
                len(_stem_token(token)) >= 4 and _stem_token(token) == _stem_token(word)
            ):
                found = match
                break
        if found is None:
            return 0
        pos = idx + found.start()
        if first_pos is None:
            first_pos = pos
        last_pos = pos
        idx = pos + len(found.group(0))

    MAX_SPAN_CHARS = 40
    if first_pos is not None and last_pos is not None:
        if (last_pos - first_pos) > MAX_SPAN_CHARS:
            return 0

    return 1


def _simple_pattern_match(text: str, pattern: str) -> bool:
    return _pattern_match_score(text, pattern) > 0


# ---------------------------------------------------------
# Quantity-detektering
# ---------------------------------------------------------


def _find_anchor(text: str, word: str) -> int:
    """Hittar mönstrets sista ord även när objektet är böjt (apparatdosa/apparatdosor)."""
    if not word:
        return -1
    exact = text.find(word)
    if exact >= 0:
        return exact
    stem = _stem_token(word)
    if len(stem) >= 4:
        for match in re.finditer(r"[a-zåäö0-9]+", text):
            if _stem_token(match.group(0)) == stem:
                return match.start()
    if len(word) >= 4:
        prefix = re.search(r"\b" + re.escape(word), text)
        if prefix:
            return prefix.start()
    return -1


def _detect_quantity_from_context(
    free_text: str,
    pattern: str,
    default_quantity: float = 1.0,
) -> float:
    """
    Försöker hitta antal i närheten av pattern.
    - ex. "3 vägguttag" → 3
    - ex. "två nya automater" → 2 (närmaste talord före mönstrets sista ord)
    - hanterar både siffror och talord. "ett par" är 2.
    Kabelarea (1,5 / 2,5 / 3G2,5 / 5G6 / 16 mm²) är inte ett antal.
    """
    from src.services.gpt_segment_match import extract_mentions, mask_non_quantity_spans

    original = (free_text or "").lower()
    text_l = mask_non_quantity_spans(original)
    patt_l = (pattern or "").strip().lower()
    patt_words = re.findall(r"[a-zåäö0-9]+", patt_l)
    last_word = patt_words[-1] if patt_words else ""
    idx_last_word = _find_anchor(text_l, last_word)

    mentions = extract_mentions(original)
    meter_values = [m.value for m in mentions if m.unit == "m"]
    count_values = [m.value for m in mentions if m.unit in {"count", "st"}]

    if meter_values:
        return float(meter_values[-1] if idx_last_word < 0 else meter_values[0])

    if idx_last_word == -1:
        if len(count_values) == 1:
            return float(count_values[0])
        return default_quantity

    window_start = max(0, idx_last_word - 40)
    context = text_l[window_start:idx_last_word].strip()

    m_digits = re.search(r"(\d+(?:[.,]\d+)?)\D*$", context)
    if m_digits:
        try:
            value = float(m_digits.group(1).replace(",", "."))
            if value > 0:
                return value
        except ValueError:
            pass

    words = re.findall(r"[a-zåäöA-ZÅÄÖ]+", context)
    if words:
        last_ctx_word = words[-1].lower()
        if last_ctx_word in SWEDISH_NUMBER_WORDS:
            return float(SWEDISH_NUMBER_WORDS[last_ctx_word])
        if len(words) >= 2 and words[-2].lower() == "ett" and last_ctx_word == "par":
            return 2.0
        # Närmaste talord längre bak, t.ex. "två nya automater".
        for word in reversed(words[:-1]):
            number = SWEDISH_NUMBER_WORDS.get(word.lower())
            if number:
                return float(number)

    if len(count_values) == 1:
        return float(count_values[0])
    return default_quantity


# ---------------------------------------------------------
# Segmentering
# ---------------------------------------------------------


def _smart_split_on_och(segment: str) -> List[str]:
    """
    Delar på 'och' om det binder ihop två separata arbetsuppgifter.
    Ex: "byta uttag och installera dimmer" → två segment.
    """
    lower = segment.lower()
    if " och " not in lower:
        return [segment]

    verbs = [
        "byta",
        "installera",
        "sätta upp",
        "montera",
        "dra",
        "koppla in",
        "koppla ur",
        "ta bort",
        "riva",
        "felsöka",
        "justera",
        "programmera",
        "flytta",
        "lägga",
        "mäta",
        "putsa",
    ]

    def has_verb(phrase_lower: str) -> bool:
        phrase_lower = phrase_lower.strip()
        if not phrase_lower:
            return False
        for v in verbs:
            if phrase_lower.startswith(v + " "):
                return True
            if " " + v + " " in phrase_lower:
                return True
            if phrase_lower == v:
                return True
        return False

    parts = segment.split(" och ")
    if len(parts) == 1:
        return [segment]

    result: List[str] = []
    current = parts[0].strip()

    for next_part in parts[1:]:
        next_clean = next_part.strip()
        if not next_clean:
            continue

        cur_has = has_verb(current.lower())
        next_has = has_verb(next_clean.lower())

        if cur_has and next_has:
            result.append(current)
            current = next_clean
        else:
            current = current + " och " + next_clean

    result.append(current)
    return result


def _split_into_segments(free_text: str) -> List[str]:
    segments: List[str] = []

    if not free_text:
        return segments

    text = re.sub(r"\s+", " ", free_text).strip()
    if not text:
        return segments

    # Punkt mellan siffror (2.5) är decimal, precis som kommatecken (2,5).
    raw_parts = re.split(r"(?:\.(?!\d)|[!?])+|,(?!\d)", text)
    for part in raw_parts:
        part = part.strip()
        if not part:
            continue
        for seg in _smart_split_on_och(part):
            seg = seg.strip()
            if seg:
                segments.append(seg)

    return segments


# ---------------------------------------------------------
# Dedupe & "samma sträcka" quantity-propagation
# ---------------------------------------------------------


def _dedupe_tasks(tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def score(task: Dict[str, Any]) -> int:
        s = 0
        task_id = (task.get("task_id") or "").lower()
        cat = (task.get("category") or "").lower()
        mf = (task.get("mapping_file") or "").lower()

        if "felsokning" in task_id:
            s += 1
        if "felsokning" in cat:
            s += 2
        if "felsokning" in mf:
            s += 2
        return s

    unique: Dict[tuple, Dict[str, Any]] = {}
    for t in tasks:
        key = (t.get("task_id"), t.get("text_segment"))
        if key in unique:
            existing = unique[key]
            if score(t) > score(existing):
                unique[key] = t
        else:
            unique[key] = t
    return list(unique.values())


def _propagate_same_distance_quantity(tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    phrases = ("samma sträcka", "samma längd", "samma väg")
    last_quantity_by_category: Dict[str, float] = {}
    new_tasks: List[Dict[str, Any]] = []

    for t in tasks:
        task = dict(t)
        seg = (task.get("text_segment") or "").lower()
        qty = task.get("quantity")
        cat = task.get("category")

        if isinstance(qty, (int, float)) and qty > 1 and cat:
            last_quantity_by_category[cat] = float(qty)

        if cat and qty in (1, 1.0) and any(p in seg for p in phrases):
            prev_qty = last_quantity_by_category.get(cat)
            if prev_qty and prev_qty > 1:
                task["quantity"] = prev_qty
                per_unit = task.get("time_minutes_per_unit")
                setup = task.get("time_minutes_setup") or 0
                if task.get("time_source") == "explicit_text" and isinstance(per_unit, (int, float)):
                    task["time_minutes_total"] = float(per_unit) * prev_qty
                elif isinstance(per_unit, (int, float)) or setup:
                    per = float(per_unit) if isinstance(per_unit, (int, float)) else 0.0
                    task["time_minutes_total"] = total_task_minutes(per, prev_qty, setup)

        new_tasks.append(task)

    return new_tasks


# ---------------------------------------------------------
# Bygg task-resultat
# ---------------------------------------------------------


def _build_task_result(
    task_def: Dict[str, Any],
    matched_pattern: str,
    text_segment: str,
) -> Dict[str, Any]:
    manual_time_minutes_per_unit = as_non_negative_float(
        task_def.get("manual_time_minutes_per_unit"),
        0.0,
    )
    # Saknas fältet är setup 0. Räknas en gång per rad, bara när antal > 0.
    setup_minutes = as_non_negative_float(task_def.get("manual_time_setup_minutes"), 0.0)

    time_source = (task_def.get("time_source") or "manual").lower()

    atl_moment = task_def.get("atl_moment")
    atl_variant = task_def.get("atl_variant")

    atl_refs = task_def.get("atl_refs") or []
    if (not atl_moment) and isinstance(atl_refs, list) and atl_refs:
        first = atl_refs[0]
        if isinstance(first, dict):
            m_val = (first.get("moment") or "").strip()
            v_val = first.get("variant", None)
            atl_moment = m_val or None
            try:
                atl_variant = int(v_val) if v_val is not None else None
            except Exception:
                atl_variant = None

    # ATL: get_atl_time_minutes returnerar minuter per enhet
    if atl_moment and atl_variant is not None and time_source in ("atl", "auto"):
        try:
            variant_int = int(atl_variant)
        except (TypeError, ValueError):
            variant_int = 0

        try:
            atl_minutes = get_atl_time_minutes(str(atl_moment), variant_int)
        except Exception:
            atl_minutes = None

        if atl_minutes is not None and atl_minutes > 0:
            manual_time_minutes_per_unit = float(atl_minutes)
            time_source = "atl"

    quantity = _detect_quantity_from_context(
        text_segment,
        matched_pattern,
        default_quantity=1.0,
    )

    time_minutes_total = total_task_minutes(
        manual_time_minutes_per_unit,
        quantity,
        setup_minutes,
    )

    atl_variant_options = None
    if atl_moment:
        try:
            atl_variant_options = get_atl_variant_options(str(atl_moment))
        except Exception:
            atl_variant_options = None

    result = {
        "task_id": task_def.get("task_id"),
        "label": task_def.get("label"),
        "category": task_def.get("category"),
        "mapping_file": task_def.get("_mapping_file"),
        "matched_pattern": matched_pattern,
        "text_segment": text_segment,
        "quantity": quantity,
        "time_source": time_source,
        "time_minutes_per_unit": manual_time_minutes_per_unit,
        "time_minutes_setup": setup_minutes,
        "time_minutes_total": time_minutes_total,
        "materials": task_def.get("materials", []),
        "atl_moment": atl_moment,
        "atl_variant": atl_variant,
        "atl_variant_options": atl_variant_options,
    }

    return result


def build_task_result(
    task_def: Dict[str, Any],
    matched_pattern: str,
    text_segment: str,
) -> Dict[str, Any]:
    """
    Publik ingång till samma task-resultat som interpret_free_text lägger i tasks[].
    Äger manuell tid och ATL-uppslag (time_minutes_per_unit / time_minutes_total).
    Total tid = manual_time_setup_minutes + tid per enhet × antal.
    Setup räknas en gång per rad och bara när antal > 0. Saknas fältet är det 0.
    """
    return _build_task_result(
        task_def=task_def,
        matched_pattern=matched_pattern,
        text_segment=text_segment,
    )


# ---------------------------------------------------------
# Publik funktion: interpret_free_text
# ---------------------------------------------------------


def interpret_free_text(free_text: str) -> Dict[str, Any]:
    """
    Tolkar fri text och returnerar ett JSON-liknande dict.
    """
    all_tasks_defs = _load_all_tasks_from_mappings()
    free_text_stripped = (free_text or "").strip()

    matched_tasks: List[Dict[str, Any]] = []
    missing_segments: List[str] = []

    segments = _split_into_segments(free_text_stripped)

    # NYTT: 1 task per segment (bästa deterministiska match)
    for segment in segments:
        best_key = None  # (score, patt_len, words_len, task_id, mapping_file, chosen_pattern)
        best_task_def = None
        best_pattern = None

        for task_def in all_tasks_defs:
            patterns: Optional[List[str]] = task_def.get("patterns")
            if not patterns:
                continue

            best_for_task = None  # (score, patt_len, words_len, chosen_pattern)
            for pattern in patterns:
                if not isinstance(pattern, str):
                    continue

                score = _pattern_match_score(segment, pattern)
                if score <= 0:
                    continue

                patt = pattern.strip()
                patt_len = len(patt)
                words_len = len(re.findall(r"[a-zåäö0-9]+", patt.lower()))
                cand = (score, patt_len, words_len, patt)

                if best_for_task is None or cand > best_for_task:
                    best_for_task = cand

            if best_for_task is None:
                continue

            score, patt_len, words_len, chosen_pattern = best_for_task

            task_id = str(task_def.get("task_id") or "")
            mapping_file = str(task_def.get("_mapping_file") or "")
            cand_key = (score, patt_len, words_len, task_id, mapping_file, chosen_pattern)

            if best_key is None or cand_key > best_key:
                best_key = cand_key
                best_task_def = task_def
                best_pattern = chosen_pattern

        if best_task_def is None or best_pattern is None:
            _log_unmatched_segment(segment)
            missing_segments.append(segment)
            continue

        result_task = _build_task_result(
            task_def=best_task_def,
            matched_pattern=best_pattern,
            text_segment=segment,
        )
        matched_tasks.append(result_task)

    matched_tasks = _dedupe_tasks(matched_tasks)
    matched_tasks = _propagate_same_distance_quantity(matched_tasks)

    total_time_minutes = sum(t.get("time_minutes_total", 0) for t in matched_tasks)
    total_time_hours = total_time_minutes / 60.0 if total_time_minutes else 0.0

    totals = {
        "tasks_count": len(matched_tasks),
        "total_time_minutes": total_time_minutes,
        "total_time_hours": total_time_hours,
    }

    meta = {
        "version": "1.0.0",
        "mapping_files": _collect_mapping_filenames(),
    }

    result: Dict[str, Any] = {
        "free_text": free_text_stripped,
        "tasks": matched_tasks,
        "totals": totals,
        "meta": meta,
        "missing_segments": missing_segments,
    }

    return result


if __name__ == "__main__":
    if len(sys.argv) > 1:
        free_text_input = " ".join(sys.argv[1:])
    else:
        free_text_input = (
            "Byta tre vägguttag i vardagsrummet, byta en strömbrytare och installera en dimmer, "
            "dra infällda rör till ett nytt uttag i sovrummet, installera en diskmaskin i köket, "
            "sätta upp en taklampa i hallen och installera en laddbox på uppfarten. "
        )

    data = interpret_free_text(free_text_input)
    print(json.dumps(data, ensure_ascii=False, indent=2))





