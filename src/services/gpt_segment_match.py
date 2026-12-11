"""
Delad segment- och kandidatlogik för /sandbox/gpt-match-tasks och
/sandbox/gpt-to-quote-draft.

Utöver att plocka segment och anropa GPT-matchningen finns här spärrar som
hindrar att osäkra eller feltolkade träffar blir offertrader:

- konfidens under en konfigurerbar gräns
- mängd som inte stämmer med källtexten
- enheter rulle och pack
- utskriven arbetstid (timmar/halvtimme)
- FK-färger (en materialrad per färg)
- talade kabelareor (3G1,5 / 3G2,5)
- saknad mängd, som aldrig gissas
"""
from __future__ import annotations

import os
import re
from typing import Any, Dict, List, Optional

DEFAULT_MIN_MATCH_CONFIDENCE = 0.75

_NUMBER_WORDS: Dict[str, float] = {
    "noll": 0,
    "en": 1,
    "ett": 1,
    "ena": 1,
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
    "elva": 11,
    "tolv": 12,
    "tretton": 13,
    "fjorton": 14,
    "femton": 15,
    "sexton": 16,
    "sjutton": 17,
    "arton": 18,
    "nitton": 19,
    "tjugo": 20,
    "trettio": 30,
    "fyrtio": 40,
    "femtio": 50,
    "sextio": 60,
    "sjuttio": 70,
    "åttio": 80,
    "attio": 80,
    "nittio": 90,
    "hundra": 100,
}

_HOUR_WORDS = {"en": 1, "ett": 1, "två": 2, "tva": 2, "tre": 3, "fyra": 4, "fem": 5, "sex": 6}

_VAGUE_RE = re.compile(
    r"\b(lite|litet|några|nagra|någon|något|nån|massa|mycket|ett\s+gäng|en\s+del)\b",
    re.IGNORECASE,
)

# Kabelarea och mått som inte är en mängd att offerera.
_NON_QUANTITY_RES = [
    re.compile(r"\d+\s*[x×]\s*\d+(?:[.,]\d+)?", re.IGNORECASE),
    re.compile(r"\d+\s*[gG]\s*\d+(?:[.,]\d+)?"),
    re.compile(r"\d+(?:[.,]\d+)?\s*mm(?:\s*²|2|\^2)?\b", re.IGNORECASE),
    re.compile(r"\d+(?:[.,]\d+)?\s*(?:millimeter|cm|ampere|amperes|amp|volt|watt)\b", re.IGNORECASE),
    re.compile(r"\b\d+\s*a\b", re.IGNORECASE),
    re.compile(r"\b[bBcC]\d{1,2}\b"),
    re.compile(r"\b(?:vp|ip|cat)\s*-?\s*\d+\b", re.IGNORECASE),
    re.compile(r"\d+\s*(?:modul(?:er)?|rader|rad)\b", re.IGNORECASE),
    re.compile(
        r"(?:en|ett|två|tva|tre|fyra|fem|sex|sju|åtta|nio|tio|\d+)\s+gånger\s+\S+(?:\s+och\s+en\s+halva?)?",
        re.IGNORECASE,
    ),
    re.compile(r"ett\s+och\s+ett\s+halvt", re.IGNORECASE),
    re.compile(r"(?:en|ett)\s+och\s+en\s+halva?", re.IGNORECASE),
    re.compile(r"två\s+och\s+en\s+halva?|tva\s+och\s+en\s+halva?", re.IGNORECASE),
    # 1,5 / 2,5 som area, inte när det står meter/st efter.
    re.compile(
        r"(?<![\d])(?:1[.,]5|2[.,]5)(?!\s*(?:meter\b|m\b|st\b|styck))",
        re.IGNORECASE,
    ),
]

_COLOR_RES = [
    ("gulgrön", re.compile(r"\bgul\s*[-/]?\s*grön[a]?|\bgulgrön[a]?|\bgulgron[a]?\b", re.IGNORECASE)),
    ("blå", re.compile(r"\bblå[a]?|\bbla[a]?\b", re.IGNORECASE)),
    ("brun", re.compile(r"\bbrun[a]?\b", re.IGNORECASE)),
    ("svart", re.compile(r"\bsvart[a]?\b", re.IGNORECASE)),
    ("grå", re.compile(r"\bgrå[a]?|\bgra[a]?\b", re.IGNORECASE)),
    ("vit", re.compile(r"\bvit[a]?\b", re.IGNORECASE)),
]


def resolve_min_confidence(override: Optional[float] = None) -> float:
    """Gräns för att en GPT-träff får bli offertrad. Env: DOCKIT_GPT_MATCH_MIN_CONFIDENCE."""
    if override is not None:
        return float(override)
    raw = (os.getenv("DOCKIT_GPT_MATCH_MIN_CONFIDENCE") or "").strip().replace(",", ".")
    if not raw:
        return DEFAULT_MIN_MATCH_CONFIDENCE
    try:
        return float(raw)
    except ValueError:
        return DEFAULT_MIN_MATCH_CONFIDENCE


def parse_confidence(value: Any) -> Optional[float]:
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number > 1.0 and number <= 100.0:
        number = number / 100.0
    return number


def mask_non_quantity_spans(text: str) -> str:
    """Ersätter kabelarea, märkdata och mått med mellanslag så de inte läses som antal."""
    masked = text or ""
    for pattern in _NON_QUANTITY_RES:
        masked = pattern.sub(lambda m: " " * len(m.group(0)), masked)
    return masked


def strip_quantity_tokens(text: str) -> str:
    """Tar bort antal (siffror och talord) så mönster matchar förbi 'Montera 4 kronbrytare'."""
    cleaned = (text or "").lower()
    cleaned = re.sub(r"\bett\s+par\b", " ", cleaned)
    for word in sorted(_NUMBER_WORDS, key=len, reverse=True):
        cleaned = re.sub(rf"\b{re.escape(word)}\b", " ", cleaned)
    cleaned = re.sub(r"\b\d+(?:[.,]\d+)?\b", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def spoken_cable_designation(text: str) -> Optional[str]:
    """
    Talad kabelarea → beteckning.
    'EXQ en och en halv' / 'ett och ett halvt' → 3G1,5
    'två och en halv' → 3G2,5
    FK-enkelledare med angivna färger är area per färg, inte en 3G-kabel.
    """
    raw = text or ""
    lowered = raw.lower()
    fk_single = bool(re.search(r"\bfk\b", lowered)) and not re.search(r"\b(?:exq|eklk)\b", lowered)

    if re.search(r"3\s*g\s*2[,.]5|tre\s+gånger\s+två\s+och\s+en\s+halv", lowered):
        return "3G2,5"
    if re.search(r"3\s*g\s*1[,.]5|tre\s+gånger\s+(?:en|ett)\s+och\s+en\s+halv", lowered):
        return "3G1,5"
    if re.search(r"två\s+och\s+en\s+halva?|tva\s+och\s+en\s+halva?", lowered):
        if fk_single:
            return None
        return "3G2,5"
    if re.search(r"ett\s+och\s+ett\s+halvt", lowered):
        if fk_single:
            return None
        return "3G1,5"
    if re.search(r"\b(?:exq|eklk)\b", lowered) and re.search(r"(?:en|ett)\s+och\s+en\s+halva?", lowered):
        return "3G1,5"
    return None


def spoken_cross_section_mm2(text: str) -> Optional[str]:
    """1,5 eller 2,5 när texten anger arean, bland annat för FK-färger."""
    lowered = (text or "").lower()
    if re.search(r"2[,.]5|två\s+och\s+en\s+halv|3\s*g\s*2", lowered):
        return "2,5"
    if re.search(r"1[,.]5|(?:en|ett)\s+och\s+en\s+halv|ett\s+och\s+ett\s+halvt|3\s*g\s*1", lowered):
        return "1,5"
    return None


def fk_colors(text: str) -> List[str]:
    """Färger på FK-enkelledare. gulgrön räknas som en färg."""
    if not re.search(r"\bfk\b", text or "", re.IGNORECASE):
        return []
    found: List[str] = []
    for name, pattern in _COLOR_RES:
        if pattern.search(text or ""):
            found.append(name)
    return found


def explicit_minutes(text: str) -> Optional[float]:
    """Utskriven arbetstid: 'en timmes', '2 timmar', 'halvtimme'."""
    lowered = (text or "").lower()
    if re.search(r"halvtimm|\bhalv\s+timm", lowered):
        return 30.0
    if re.search(r"(?:en|ett)\s+och\s+en\s+halv\s+timm", lowered):
        return 90.0
    match = re.search(r"(\d+(?:[.,]\d+)?)\s*timm", lowered)
    if match:
        return float(match.group(1).replace(",", ".")) * 60.0
    match = re.search(r"\b(en|ett|två|tva|tre|fyra|fem|sex)\s+timm", lowered)
    if match:
        return float(_HOUR_WORDS[match.group(1)]) * 60.0
    return None


_SHORT_CODES = {"exq", "eklk", "fk", "vp", "led", "cat", "rk"}


def _norm_token(word: str) -> str:
    for suffix in ("ningen", "arna", "erna", "orna", "en", "na", "et"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def _content_tokens(text: str) -> set:
    words = re.findall(r"[a-zåäö0-9]{2,}", (text or "").lower())
    stop = {
        "montera", "installera", "dra", "byta", "sätta", "satta", "koppla",
        "meter", "styck", "rulle", "rullar", "paket", "pack",
        "detta", "denna", "eller", "samt", "också", "ocks", "totalt", "jordad", "jordade",
        "jordat", "ovanför", "under", "hallen", "köket",
    }
    found = set()
    for word in words:
        if word.isdigit() or word in stop:
            continue
        token = _norm_token(word)
        if token in _SHORT_CODES or len(token) >= 4:
            found.add(token)
    return found


def explicit_minutes_for_segment(segment: str, job_text: str) -> Optional[float]:
    direct = explicit_minutes(segment)
    if direct is not None:
        return direct
    if not job_text:
        return None
    hits: List[tuple] = []
    for sentence in re.split(r"(?<=[.!?])\s+", job_text):
        minutes = explicit_minutes(sentence)
        if minutes is None:
            continue
        overlap = _content_tokens(segment) & _content_tokens(sentence)
        overlap -= {"hallen", "köket", "koket", "vardagsrummet", "rummet", "badrummet"}
        if overlap:
            hits.append((len(overlap), minutes))
    if not hits:
        return None
    hits.sort(reverse=True)
    if len(hits) > 1 and hits[0][0] == hits[1][0] and hits[0][1] != hits[1][1]:
        return None
    return hits[0][1]


class Mention:
    def __init__(
        self,
        value: float,
        unit: str,
        *,
        pack_size: Optional[float] = None,
        roll_meters: Optional[float] = None,
        context: str = "",
    ) -> None:
        self.value = value
        self.unit = unit
        self.pack_size = pack_size
        self.roll_meters = roll_meters
        self.context = context


def _read_number(text: str, index: int) -> Optional[tuple]:
    if text.startswith("ett par", index) or re.match(r"ett\s+par\b", text[index:]):
        match = re.match(r"ett\s+par\b", text[index:])
        assert match is not None
        return 2.0, index + match.end()
    match = re.match(r"\d+(?:[.,]\d+)?", text[index:])
    if match:
        return float(match.group(0).replace(",", ".")), index + match.end()
    for word in sorted(_NUMBER_WORDS, key=len, reverse=True):
        # "hundrapack" har ingen ordgräns mellan talet och pack.
        if re.match(rf"{re.escape(word)}(?:\b|(?=pack\b))", text[index:]):
            return _NUMBER_WORDS[word], index + len(word)
    return None


def _following(text: str, index: int) -> str:
    return text[index:index + 40].strip()


def extract_mentions(text: str) -> List[Mention]:
    """Antal, meter, rulle och pack. Kabelarea och märkdata är redan maskade."""
    masked = mask_non_quantity_spans((text or "").lower())
    mentions: List[Mention] = []
    index = 0
    length = len(masked)
    pending_pack_count: Optional[float] = None
    while index < length:
        if masked[index].isspace():
            index += 1
            continue
        parsed = _read_number(masked, index)
        if parsed is None:
            index += 1
            continue
        value, end = parsed
        if value <= 0:
            index = max(end, index + 1)
            continue
        rest = masked[end:]
        roll = re.match(r"\s+rull(?:e|ar|en|n)?\b", rest)
        if roll:
            cursor = end + roll.end()
            length_match = re.search(
                r"\b(?:på|om|à|a)\s+(\d+(?:[.,]\d+)?)\s*(?:meter|m)\b",
                masked[cursor:cursor + 48],
            )
            roll_meters = None
            if length_match:
                roll_meters = float(length_match.group(1).replace(",", "."))
                cursor += length_match.end()
            mentions.append(Mention(value, "rulle", roll_meters=roll_meters, context=_following(masked, cursor)))
            index = cursor
            continue
        if re.match(r"\s+\S*pack\b", rest) and not re.match(r"\s*-?\s*pack\b", rest):
            # "två hundrapack": siffran är antal paket, nästa ord bär storleken.
            pending_pack_count = value
            index = end
            continue
        pack = re.match(r"\s*-?\s*pack\b", rest)
        if pack:
            size = value
            count = pending_pack_count if pending_pack_count is not None else 1.0
            pending_pack_count = None
            cursor = end + pack.end()
            mentions.append(Mention(count, "pack", pack_size=size, context=_following(masked, cursor)))
            index = cursor
            continue
        pieces = re.match(r"\s*(?:st|stycken|styck)\b", rest)
        if pieces:
            cursor = end + pieces.end()
            mentions.append(Mention(value, "st", context=_following(masked, cursor)))
            index = cursor
            continue
        meters = re.match(r"\s*(?:meter|m)\b", rest)
        if meters:
            cursor = end + meters.end()
            mentions.append(Mention(value, "m", context=_following(masked, cursor)))
            index = cursor
            continue
        packet = re.match(r"\s+paket\b", rest)
        if packet:
            cursor = end + packet.end()
            size_match = re.match(r"\s+(?:om|med|på)\s+(\d+(?:[.,]\d+)?)", masked[cursor:])
            pack_size = None
            if size_match:
                pack_size = float(size_match.group(1).replace(",", "."))
                cursor += size_match.end()
            mentions.append(Mention(value, "pack", pack_size=pack_size, context=_following(masked, cursor)))
            index = cursor
            continue
        if re.match(r"\s+[a-zåäö]", rest):
            mentions.append(Mention(value, "count", context=_following(masked, end)))
            index = end
            continue
        index = max(end, index + 1)
    return mentions


def is_vague_quantity(text: str) -> bool:
    return _VAGUE_RE.search(text or "") is not None


def _clarification_question(text: str) -> str:
    cleaned = _VAGUE_RE.sub(" ", text or "")
    cleaned = re.sub(
        r"\b(montera|installera|dra|drar|byta|byt|sätta|sätt|koppla|fästa|utföra)\b",
        " ",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .,:;")
    thing = cleaned or "momentet"
    return f"Hur många {thing} ska tas med? Mängden står inte i texten och gissas inte."


def task_count_unit(task_def: Dict[str, Any]) -> str:
    unit = str(task_def.get("default_unit") or "").strip().lower()
    if unit in {"m", "meter"}:
        return "m"
    if unit in {"st", "styck", "stycken"}:
        return "st"
    quantity_type = str(task_def.get("quantity_type") or "").strip().lower()
    if quantity_type in {"per_meter", "meter"}:
        return "m"
    label = f"{task_def.get('label') or ''} {task_def.get('task_id') or ''}".lower()
    if re.search(r"\b(dra|förlägg|forlagg)\b", label) and re.search(r"kabel|rör|ror|kanal|flex", label):
        return "m"
    return "st"


def _values_for_unit(mentions: List[Mention], unit: str) -> List[float]:
    if unit == "m":
        meters = [m.value for m in mentions if m.unit == "m"]
        if meters:
            return meters
    counts = [m.value for m in mentions if m.unit in {"count", "st"}]
    if counts:
        return counts
    return [m.value for m in mentions if m.unit == "m"]


def _object_tokens(text: str) -> set:
    return _content_tokens(text)


def _rescue_meter_quantity(segment: str, job_text: str, other_segments: List[str]) -> Optional[float]:
    """Workplanen skriver ibland om '15 meter' till '1 meter'. Ta längden från källtexten."""
    segment_tokens = _object_tokens(segment)
    if not segment_tokens or not job_text:
        return None
    job_hits = []
    for mention in extract_mentions(job_text):
        if mention.unit != "m" or mention.value <= 1:
            continue
        context_tokens = _object_tokens(mention.context)
        if segment_tokens & context_tokens:
            job_hits.append((mention.value, context_tokens & segment_tokens))
    if len(job_hits) != 1:
        return None
    shared = job_hits[0][1]
    others = 0
    for other in other_segments:
        if _object_tokens(other) & shared:
            others += 1
    if others:
        return None
    return job_hits[0][0]


def _job_quantity_hits(segment: str, job_text: str) -> List[tuple]:
    """(överlappets storlek, mängd) för mängder i källtexten som hör till segmentet."""
    segment_tokens = _object_tokens(segment)
    hits = []
    for mention in extract_mentions(job_text):
        if mention.unit in {"rulle", "pack"}:
            continue
        shared = _object_tokens(mention.context) & segment_tokens
        if shared:
            hits.append((len(shared), mention.value))
    if not hits:
        return []
    best = max(hit[0] for hit in hits)
    return [hit for hit in hits if hit[0] == best]


def _peer_count(segment: str, other_segments: List[str]) -> int:
    tokens = _object_tokens(segment)
    if not tokens:
        return 1
    head = max(tokens, key=len)
    peers = 1
    for other in other_segments:
        if head in _object_tokens(other):
            peers += 1
    return peers


def _borrow_job_quantity(
    segment: str,
    job_text: str,
    other_segments: List[str],
    unit: str,
    gpt_quantity: Optional[float],
) -> Optional[float]:
    if is_vague_quantity(segment) or not job_text:
        return None
    hits = _job_quantity_hits(segment, job_text)
    unique = {value for _, value in hits}
    if len(unique) != 1:
        return None
    value = unique.pop()
    peers = _peer_count(segment, other_segments)
    # Workplanen delar "fyra uttag" i fyra segment. Då är 1 per segment rätt,
    # inte 4 på varje rad.
    if peers > 1:
        if gpt_quantity == 1 and value == float(peers):
            return 1.0
        return None
    if unit == "m" and value < 1:
        return None
    return value


def _review(reason: str, detail: str, question: str = "") -> Dict[str, Any]:
    return {
        "action": "review",
        "reason": reason,
        "detail": detail,
        "question": question,
        "quantity": None,
        "quantity_adjusted": False,
        "explicit_minutes": None,
        "materials": None,
        "cable_designation": None,
        "cable_label": None,
    }


def assess_gpt_match(
    *,
    segment_text: str,
    job_text: str,
    gpt_quantity: Optional[float],
    confidence: Any,
    task_def: Dict[str, Any],
    other_segment_texts: Optional[List[str]] = None,
    min_confidence: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Avgör om en GPT-träff får bli en offertrad.
    action 'accept' bär mängd, eventuell tid från texten och material som ska användas.
    action 'review' ska inte bli en prissatt rad.
    """
    threshold = resolve_min_confidence(min_confidence)
    conf = parse_confidence(confidence)
    if conf is None or conf < threshold:
        shown = "saknas" if conf is None else f"{conf:.2f}".replace(".", ",")
        limit = f"{threshold:.2f}".replace(".", ",")
        return _review(
            "low_confidence",
            f"Konfidens {shown} är under gränsen {limit}.",
            f"Matchningen är för osäker (konfidens {shown}, gräns {limit}) och blev inte en offertrad. Stämmer momentet?",
        )

    others = [t for t in (other_segment_texts or []) if t]
    unit = task_count_unit(task_def)
    minutes = explicit_minutes_for_segment(segment_text, job_text or "")
    designation = spoken_cable_designation(segment_text)
    mentions = extract_mentions(segment_text)
    vague = is_vague_quantity(segment_text)

    rolls = [m for m in mentions if m.unit == "rulle"]
    packs = [m for m in mentions if m.unit == "pack"]
    quantity: Optional[float] = None
    adjusted = False

    if rolls:
        if unit == "m" and all(m.roll_meters for m in rolls):
            quantity = sum(m.value * float(m.roll_meters or 0) for m in rolls)
        else:
            return _review(
                "unknown_unit_conversion",
                "Texten anger rulle, och längden per rulle är inte känd. Antalet rullar används inte som meter.",
                "Hur många meter gäller? Texten anger rulle och längden per rulle är inte känd, så mängden gissas inte.",
            )
    elif packs:
        if unit == "st" and all(m.pack_size for m in packs):
            quantity = sum(m.value * float(m.pack_size or 0) for m in packs)
        else:
            return _review(
                "unknown_unit_conversion",
                "Texten anger pack/paket utan känd styckmängd, eller enheten går inte att räkna om.",
                "Hur många styck gäller? Förpackningens storlek står inte i texten och gissas inte.",
            )
    else:
        values = _values_for_unit(mentions, unit)
        unique = set(values)
        if vague and not unique:
            return _review(
                "missing_quantity",
                "Mängden är ungefärlig (till exempel lite eller några) och gissas inte.",
                _clarification_question(segment_text),
            )
        if len(unique) > 1:
            if gpt_quantity in unique:
                quantity = float(gpt_quantity) if gpt_quantity is not None else None
            else:
                return _review(
                    "quantity_mismatch",
                    "Texten innehåller flera mängder och GPT-värdet matchar ingen av dem.",
                    "Vilken mängd gäller? Texten går att läsa på mer än ett sätt och gissas inte.",
                )
        elif len(unique) == 1:
            quantity = unique.pop()
        else:
            quantity = _borrow_job_quantity(segment_text, job_text or "", others, unit, gpt_quantity)

        if quantity is None and minutes is None:
            return _review(
                "missing_quantity",
                "Ingen mängd står i texten.",
                _clarification_question(segment_text),
            )
        if quantity is None and minutes is not None:
            quantity = 1.0

    if quantity == 1 and unit == "m":
        rescued = _rescue_meter_quantity(segment_text, job_text or "", others)
        if rescued and rescued != quantity:
            quantity = rescued
            adjusted = True

    if gpt_quantity is not None and quantity is not None and abs(float(gpt_quantity) - float(quantity)) > 1e-6:
        adjusted = True

    materials = None
    cable_label = None
    colors = fk_colors(segment_text)
    if len(colors) >= 2 and unit == "m" and quantity and quantity > 0:
        mm2 = spoken_cross_section_mm2(segment_text)
        size = f" {mm2} mm²" if mm2 else ""
        materials = [
            {
                "ref": "FK-" + color.upper().replace("Å", "A").replace("Ä", "A").replace("Ö", "O"),
                "description": f"FK{size} {color}",
                "quantity": float(quantity),
                "unit": "m",
            }
            for color in colors
        ]
    elif designation:
        kind = "EXQ" if re.search(r"\bexq\b", segment_text, re.IGNORECASE) else ""
        if not kind and re.search(r"\beklk\b", segment_text, re.IGNORECASE):
            kind = "EKLK"
        cable_label = f"{kind} {designation}".strip()
        materials = [
            {
                "description": cable_label,
                "quantity_per_unit": 1,
                "unit": "m" if unit == "m" else "st",
            }
        ]

    return {
        "action": "accept",
        "reason": "",
        "detail": "",
        "question": "",
        "quantity": float(quantity),
        "quantity_adjusted": adjusted,
        "explicit_minutes": minutes,
        "materials": materials,
        "cable_designation": designation,
        "cable_label": cable_label,
    }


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
