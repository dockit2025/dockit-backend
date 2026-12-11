"""
Småmaterialpaket: en klumpsumma per jobb för fästmaterial, skruv, plugg, clips
och liknande. Hantverkaren väljer storlek per offert: small, medium, large
eller ingen.

Belopp (exkl. moms):
  1) hantverkarens egna belopp i knowledge/customers/<craftsman_id>/markup.json
     (samma gitignorerade fil som påslagen), nyckel "smamaterial_paket":
         {"smamaterial_paket": {"small": 175, "medium": 320, "large": 550,
                                "apply_markup": false}}
     En storlek som saknas där tar standardvärdet.
  2) annars standardvärdena (produktdefault, inte kundpris):
         small 150 kr, medium 300 kr, large 500 kr

Påslag: paketet får som standard INGET påslag, eftersom beloppet är
hantverkarens eget. Det går att slå på med "apply_markup": true i samma fil.
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional, Tuple

from src.services import pricing

SIZES: Tuple[str, ...] = ("small", "medium", "large")

#: Standardbelopp i kr exkl. moms (produktdefault).
DEFAULT_AMOUNTS: Dict[str, float] = {"small": 150.0, "medium": 300.0, "large": 500.0}

SETTINGS_KEY = "smamaterial_paket"
PRICE_SOURCE = "smamaterial_paket"
REF = "SMAMATERIAL-PAKET"
WARNING_INVALID_SIZE = "ogiltig storlek på småmaterialpaket – ingen rad tillagd"


def normalize_size(value: Any) -> Optional[str]:
    """"Medium " -> "medium". None eller tom sträng -> None. Ogiltigt -> ValueError."""
    if value is None:
        return None
    s = str(value).strip().lower()
    if not s or s in ("ingen", "none", "null"):
        return None
    if s not in SIZES:
        raise ValueError(f"ogiltig storlek: {value!r}")
    return s


def _amount(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    if v != v or v < 0:
        return None
    return v


def _craftsman_settings(craftsman_id: Optional[str]) -> Dict[str, Any]:
    """HOOK: hantverkarens inställningar. Samma fil som påslagen (markup.json)."""
    data = pricing._load_markup_settings(craftsman_id)
    block = data.get(SETTINGS_KEY) if isinstance(data, dict) else None
    return block if isinstance(block, dict) else {}


def get_package_amounts(craftsman_id: Optional[str]) -> Dict[str, float]:
    """Belopp per storlek: hantverkarens värde om satt, annars standard."""
    own = _craftsman_settings(craftsman_id)
    out: Dict[str, float] = {}
    for size in SIZES:
        v = _amount(own.get(size))
        out[size] = DEFAULT_AMOUNTS[size] if v is None else v
    return out


def package_gets_markup(craftsman_id: Optional[str]) -> bool:
    """Standard: False (inget påslag på paketet)."""
    return _craftsman_settings(craftsman_id).get("apply_markup") is True


def build_package_line(
    size: Any,
    craftsman_id: Optional[str] = None,
    customer_id: Optional[str] = None,
    quote_markup_pct: Any = None,
    quote_markup_scope: Any = None,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """
    Bygger paketets materialrad. Returnerar (rad, varning).
      - ingen storlek (None/"ingen")  -> (None, None)
      - ogiltig storlek              -> (None, WARNING_INVALID_SIZE)
      - annars                       -> (rad, None)
    """
    try:
        norm = normalize_size(size)
    except ValueError:
        return None, WARNING_INVALID_SIZE
    if norm is None:
        return None, None

    amount = get_package_amounts(craftsman_id)[norm]
    if amount <= 0:  # belopp 0 betyder ingen rad
        return None, None
    price = amount
    markup_pct, markup_source = 0.0, "none"
    if craftsman_id and package_gets_markup(craftsman_id):
        markup_pct, markup_source = pricing.resolve_markup(
            craftsman_id, customer_id, quote_markup_pct, quote_markup_scope
        )
        price = pricing._apply_markup(amount, markup_pct)

    line = {
        "kind": "material",
        "line_type": "material",
        "is_rot_eligible": False,
        "ref": REF,
        "description": f"Småmaterial ({norm})",
        "qty": 1.0,
        "unit_price_sek": price,
        "line_total_sek": price,
        "price_source": PRICE_SOURCE,
        "price_warning": None,
        "smamaterial_size": norm,
        "smamaterial_amount_sek": amount,
        "markup_pct": markup_pct,
        "markup_source": markup_source,
    }
    return line, None


def is_package_line(line: Any) -> bool:
    """True om raden (dict eller modell) är paketets rad (ref SMAMATERIAL-PAKET)."""
    ref = line.get("ref") if isinstance(line, dict) else getattr(line, "ref", None)
    return str(ref or "").strip().upper() == REF


def split_package_lines(lines):
    """Delar upp i (övriga rader, befintliga paketrader), i ursprunglig ordning."""
    others = [l for l in lines if not is_package_line(l)]
    existing = [l for l in lines if is_package_line(l)]
    return others, existing


def _field_sent(payload, name: str) -> bool:
    """True om fältet faktiskt skickades i requesten (skiljer utelämnat från null)."""
    fields = getattr(payload, "model_fields_set", None)
    if fields is None:
        fields = getattr(payload, "__fields_set__", set())
    return name in fields


def _existing_as_dict(line: Any) -> Dict[str, Any]:
    if isinstance(line, dict):
        d = dict(line)
    else:
        d = {
            "kind": getattr(line, "kind", "material"),
            "ref": getattr(line, "ref", REF),
            "description": getattr(line, "description", ""),
            "qty": float(getattr(line, "qty", 1) or 0),
            "unit_price_sek": float(getattr(line, "unit_price_sek", 0) or 0),
        }
    d["kind"] = d.get("kind") or "material"
    d["ref"] = REF
    d["line_type"] = "material"
    d["is_rot_eligible"] = False
    d["price_source"] = PRICE_SOURCE
    d.setdefault("price_warning", None)
    qty = float(d.get("qty", 1) or 0)
    d["line_total_sek"] = qty * float(d.get("unit_price_sek", 0) or 0)
    return d


def apply_package(
    lines,
    payload,
    craftsman_id: Optional[str],
    customer_id: Optional[str],
    markup_already_applied: bool = True,
) -> Tuple[list, Dict[str, Any]]:
    """
    Ser till att det finns högst en paketrad i lines, sist.

    Regler:
      - smamaterial_paket angiven med storlek: befintliga paketrader tas bort och
        en ny rad läggs till (byte av storlek). Belopp 0 ger ingen rad.
      - smamaterial_paket angiven som null/"ingen": paketet tas bort.
      - smamaterial_paket utelämnad: en befintlig paketrad i lines behålls
        (flyttas sist, dubbletter tas bort), annars ingen rad.
      - ogiltig storlek: som utelämnad, plus smamaterial_warning i svaret.

    markup_already_applied: True om anroparen redan lagt påslag på lines
    (en behållen paketrad lämnas då som den är). False om inget påslag lagts
    (t.ex. create_quote); då får en behållen rad påslag bara om det är påslaget.

    Returnerar (nya lines, extra svarsfält).
    """
    others, existing = split_package_lines(list(lines))
    extra: Dict[str, Any] = {}
    sent = _field_sent(payload, SETTINGS_KEY)
    size = getattr(payload, SETTINGS_KEY, None)

    norm: Optional[str] = None
    invalid = False
    if sent:
        try:
            norm = normalize_size(size)
        except ValueError:
            invalid = True

    if sent and not invalid and norm is not None:
        # ny eller ändrad storlek
        line, _ = build_package_line(
            norm, craftsman_id, customer_id,
            getattr(payload, "markup_percent", None),
            getattr(payload, "markup_scope", None),
        )
        if line is not None and line["smamaterial_amount_sek"] > 0:
            others.append(line)
            extra[SETTINGS_KEY] = norm
        return others, extra

    if sent and not invalid and norm is None:
        return others, extra  # uttryckligen inget paket: ta bort

    if invalid:
        extra["smamaterial_warning"] = WARNING_INVALID_SIZE

    # utelämnad (eller ogiltig): behåll befintlig paketrad om den finns
    if existing:
        kept = _existing_as_dict(existing[0])
        if float(kept.get("unit_price_sek", 0) or 0) > 0:
            if (
                not markup_already_applied
                and craftsman_id
                and package_gets_markup(craftsman_id)
            ):
                pct, src = pricing.resolve_markup(
                    craftsman_id, customer_id,
                    getattr(payload, "markup_percent", None),
                    getattr(payload, "markup_scope", None),
                )
                kept["unit_price_sek"] = pricing._apply_markup(kept["unit_price_sek"], pct)
                kept["line_total_sek"] = kept["qty"] * kept["unit_price_sek"]
            others.append(kept)
            extra[SETTINGS_KEY] = kept.get("smamaterial_size") or _size_from_description(
                kept.get("description")
            )
            if extra[SETTINGS_KEY] is None:
                extra.pop(SETTINGS_KEY)
    return others, extra


def _size_from_description(desc: Any) -> Optional[str]:
    d = str(desc or "").lower()
    for size in SIZES:
        if f"({size})" in d:
            return size
    return None


def append_package(
    out_lines,
    payload,
    craftsman_id: Optional[str],
    customer_id: Optional[str],
) -> Dict[str, Any]:
    """Som apply_package men ändrar out_lines på plats (utkast: make_draft, material_draft)."""
    new_lines, extra = apply_package(out_lines, payload, craftsman_id, customer_id, True)
    out_lines[:] = new_lines
    return extra
