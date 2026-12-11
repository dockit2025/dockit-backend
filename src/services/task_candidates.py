from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from src.services.gpt_segment_match import strip_quantity_tokens

# Verb och utfyllnad som finns i nästan alla moment och inte får styra urvalet.
_GENERIC = {
    "installera", "installer", "montera", "monter", "dra", "drar", "byta", "byt",
    "sätta", "satt", "sätt", "koppla", "lägga", "lagga", "förlägga", "forlagga",
    "utföra", "utfor", "göra", "gora", "fästa", "fasta", "ansluta", "och", "att",
    "med", "för", "till", "som", "den", "det", "av", "på", "om", "under", "över",
    "ovanför", "vid", "eller", "samt", "nya", "nytt", "ny", "extra", "befintlig",
    "vita", "vit", "svart", "brun", "blå", "vanlig", "vanliga", "meter", "styck", "stycken",
}

# Specialitet som inte ska dra in fel rum/produkt när orden saknas i segmentet.
_SPECIALTY = {
    "badrum", "badrummet", "kok", "kök", "tv", "wifi", "spis", "ugn", "spegel",
    "motor", "hdmi", "soundbar", "utomhus", "utebelysning", "mark",
}

_SYNONYM_GROUPS = [
    ["spotlight", "spot", "spott", "spottar", "downlight", "downlights"],
    ["uttag", "vägguttag", "vagguttag", "dubbeluttag", "eluttag"],
    ["dimmer", "universaldimmer", "dimmers"],
    ["dosa", "apparatdosa", "apparatdosor", "kopplingsdosa", "kopplingsdosor", "takdosa", "takdosor", "dosor"],
    ["kabel", "fk", "exq", "eklk", "ledare"],
    ["rör", "ror", "vp", "flexrör", "flexror", "vprör", "vpror"],
    ["kanal", "kabelkanal"],
    ["nätverk", "natverk", "nätverkskabel", "natverkskabel", "datakabel", "cat"],
    ["datauttag", "rj45", "nätverksuttag", "natverksuttag"],
    ["säkring", "sakring", "säkringar", "sakringar", "automatsäkring", "automatsakring", "dvärgbrytare", "dvargbrytare"],
    ["jordfelsbrytare", "jfb"],
    ["central", "elcentral", "normcentral"],
    ["laddbox", "laddare", "elbilsladdare", "easee"],
    ["armatur", "takarmatur", "armaturer", "ledarmatur"],
    ["brytare", "strömbrytare", "strombrytare", "trappbrytare"],
    ["kronbrytare", "kron"],
    ["belysning", "utomhusbelysning", "utebelysning"],
    ["klammer", "kabelklammer"],
]

_SYNONYM = {}
for _group in _SYNONYM_GROUPS:
    _canon = _group[0]
    for _word in _group:
        _SYNONYM[_word] = _canon

_SUFFIXES = ("orna", "arna", "erna", "or", "ar", "er", "en", "na", "s", "a")


def _stem(token: str) -> str:
    for suffix in _SUFFIXES:
        if token.endswith(suffix) and len(token) - len(suffix) >= 4:
            return token[: -len(suffix)]
    return token


def _tokenize(text: str) -> List[str]:
    parts = re.findall(r"[a-zåäö0-9]+", (text or "").lower())
    tokens: List[str] = []
    for part in parts:
        bits = re.findall(r"[a-zåäö]+|\d+", part)
        if len(bits) == 1 and bits[0].isalpha():
            if len(bits[0]) >= 2:
                tokens.append(bits[0])
        else:
            for bit in bits:
                if bit.isalpha() and len(bit) >= 2:
                    tokens.append(bit)
    return tokens


def _forms(text: str) -> set:
    found = set()
    for token in _tokenize(strip_quantity_tokens(text)):
        if token in _GENERIC:
            continue
        stemmed = _stem(token)
        if stemmed in _GENERIC:
            continue
        canon = _SYNONYM.get(stemmed, _SYNONYM.get(token, stemmed))
        if canon and canon not in _GENERIC:
            found.add(canon)
        # Behåll den specifika ytan (utomhusbelysning) så den inte bara blir "belysning".
        for extra in (token, stemmed):
            if extra and extra not in _GENERIC and len(extra) >= 6 and extra != canon:
                found.add(extra)
    return found


def _score_segment_to_task(segment: str, task: Dict[str, Any]) -> Tuple[int, int, int]:
    segment_forms = _forms(segment)
    if not segment_forms:
        return (0, 0, 0)

    label = str(task.get("label") or "")
    task_id = str(task.get("task_id") or "").replace("_", " ").replace("-", " ")
    label_forms = _forms(f"{label} {task_id}")
    patterns = [p for p in (task.get("patterns") or []) if isinstance(p, str)]

    best = 0
    patt_hits = 0
    best_len = 0
    matched_forms: set = set()
    overlap = segment_forms & label_forms
    if overlap:
        matched_forms |= overlap
        best = 6 * len(overlap) + sum(min(len(token), 12) for token in overlap)

    segment_lower = strip_quantity_tokens(segment).lower()
    for pattern in patterns:
        pattern_forms = _forms(pattern)
        if pattern_forms:
            shared = segment_forms & pattern_forms
            if shared:
                matched_forms |= shared
                coverage = len(shared) / len(pattern_forms)
                value = 8 * len(shared) + int(24 * coverage) + sum(min(len(token), 12) for token in shared)
                if coverage >= 0.999:
                    value += 18
                    patt_hits += 1
                if value > best:
                    best = value
        pattern_lower = pattern.lower().strip()
        if pattern_lower and pattern_lower in segment_lower:
            patt_hits += 1
            best_len = max(best_len, len(pattern_lower))
            best += 28

    specialty = (_forms(" ".join(_SPECIALTY)) & label_forms) - segment_forms
    # _forms på specialty-orden ger kanoniska former; jämför råa ord också.
    raw_label = set(_tokenize(f"{label} {task_id}"))
    raw_segment = set(_tokenize(segment))
    for word in _SPECIALTY:
        if word in raw_label and word not in raw_segment:
            specialty.add(word)
    if specialty:
        best -= 30 * len(specialty)

    # Ord som står tidigt i segmentet ("dra kabel ... uttag") väger tyngre än ett biord sist.
    if matched_forms and best > 0:
        plain = strip_quantity_tokens(segment)
        earliest = None
        for token in matched_forms:
            position = plain.find(token)
            if position >= 0 and (earliest is None or position < earliest):
                earliest = position
        if earliest is not None:
            best += max(0, 30 - earliest)

    if best < 0:
        best = 0
    return (int(best), int(patt_hits), int(best_len))


def _select_top_patterns(segment: str, patterns: List[str], max_patterns: int) -> List[str]:
    segment_forms = _forms(segment)
    segment_lower = strip_quantity_tokens(segment).lower()
    scored: List[Tuple[int, str]] = []
    for pattern in patterns or []:
        if not isinstance(pattern, str):
            continue
        cleaned = pattern.strip()
        if not cleaned:
            continue
        score = 0
        if cleaned.lower() in segment_lower:
            score += 100
        shared = segment_forms & _forms(cleaned)
        score += 8 * len(shared)
        score += min(len(cleaned), 30) // 3
        scored.append((score, cleaned))

    scored.sort(key=lambda item: item[0], reverse=True)
    chosen: List[str] = []
    for _, pattern in scored[:max_patterns]:
        if pattern not in chosen:
            chosen.append(pattern)
    return chosen


def build_candidates_by_segment(
    segments: List[Dict[str, Any]],
    all_tasks: List[Dict[str, Any]],
    *,
    max_tasks_per_segment: int = 10,
    max_patterns_per_task: int = 8,
) -> Dict[str, List[Dict[str, Any]]]:
    """
    Väljer få kandidater per segment. Antal i texten ignoreras, böjningar och
    el-synonymer räknas, och träffar utan gemensamt innehållsord tas inte med.
    """
    result: Dict[str, List[Dict[str, Any]]] = {}

    for seg in segments:
        seg_id = str(seg.get("segment_id") or "").strip()
        seg_text = str(seg.get("segment_text") or "").strip()
        if not seg_id or not seg_text:
            continue

        scored_tasks: List[Tuple[Tuple[int, int, int], Dict[str, Any]]] = []
        for task in all_tasks:
            if not isinstance(task, dict):
                continue
            task_id = (task.get("task_id") or "").strip()
            if not task_id:
                continue
            score_tuple = _score_segment_to_task(seg_text, task)
            if score_tuple[0] <= 0:
                continue
            scored_tasks.append((score_tuple, task))

        scored_tasks.sort(key=lambda item: (item[0][0], item[0][1], item[0][2]), reverse=True)
        if scored_tasks:
            cutoff = max(8, int(scored_tasks[0][0][0] * 0.30))
            scored_tasks = [item for item in scored_tasks if item[0][0] >= cutoff]
        top_scored = scored_tasks[:max_tasks_per_segment]

        candidates: List[Dict[str, Any]] = []
        for score_tuple, task in top_scored:
            score, patt_hits, best_patt_len = score_tuple
            patterns = task.get("patterns") or []
            patterns_trimmed = _select_top_patterns(seg_text, patterns, max_patterns_per_task)
            candidates.append(
                {
                    "task_id": task.get("task_id"),
                    "label": task.get("label"),
                    "category": task.get("category"),
                    "patterns": patterns_trimmed,
                    "notes": task.get("notes"),
                    "mapping_file": task.get("_mapping_file"),
                    "score": int(score),
                    "patt_hits": int(patt_hits),
                    "best_patt_len": int(best_patt_len),
                }
            )

        result[seg_id] = candidates

    return result
