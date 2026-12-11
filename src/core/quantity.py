"""
Mängduttag ur fri text. Regler enligt rules/quantity_extraction.md.
"""
from typing import Tuple, Optional
import re

# Längre enheter före "m", så att "16 mm²" inte läses som 16 meter.
RE_QTY = re.compile(
    r"(?P<qty>\d+[.,]?\d*)\s*(?P<unit>stycken|meter|mm2|mm²|mm|m2|m³|m3|cm|dm|kvadrat|punkter?|st|m)\b",
    re.I,
)
_DIMENSION_UNITS = {"mm", "mm2", "mm²", "cm", "dm"}

def extract_qty(text: str) -> Tuple[float, str, bool]:
    """
    return (qty, unit, is_default)
    Kabelarea (3G2,5, 1,5, 16 mm²) är inte en mängd.
    """
    from src.services.gpt_segment_match import mask_non_quantity_spans

    cleaned = mask_non_quantity_spans(text or "")
    for match in RE_QTY.finditer(cleaned):
        unit = match.group("unit").lower().replace("m2", "m²").replace("m3", "m³")
        if unit in _DIMENSION_UNITS:
            continue
        qty = float(match.group("qty").replace(",", "."))
        if qty <= 0:
            continue
        return (qty, unit, False)
    return (1.0, "", True)

