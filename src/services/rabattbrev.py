"""
Import av rabattbrev (grossistens rabatter per hantverkare) och beräkning av nettopris.

Stöder i dag Rexels format:

  <materialgrupp>;<rabatt>;      t.ex.  18SCI;795;     (gruppfil, 62006522.txt)
  <artikelnummer>;<rabatt>;      t.ex.  2740746;690;    (artikelfil, *_ItemDiscount.txt)

Rabatten anges i tiondels procent (795 = 79,5 %). Filerna är ISO-8859-1 med
CRLF och avslutande semikolon, och materialgrupper kan innehålla Å/Ä/Ö (t.ex. 18SCÅ).

Regel för nettopris (se compute_net):

    net = GN * (1 - rabatt)
    rabatt = artikelrabatt om den finns, annars grupprabatt för artikelns
             materialgrupp, annars 0

Rabattbrev är hantverkarspecifik, känslig data. Profilen sparas UTANFÖR git:

    knowledge/customers/<craftsman_id>/discounts_rexel.json

(.gitignore innehåller regeln knowledge/customers/*/discounts_*.json.)

Påslag (markup) hör inte hemma här. Se hook i pricing.get_price_breakdown.
"""

from __future__ import annotations

import json
import re
import unicodedata
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

ROOT = Path(__file__).resolve().parents[2]
CUSTOMERS_DIR = ROOT / "knowledge" / "customers"

SCHEMA_VERSION = 1
WHOLESALER_REXEL = "rexel"

# Rabatt i tiondels procent: 0..1000 (0 – 100,0 %)
MAX_TENTHS = 1000

_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@+-]*$")

PathLike = Union[str, Path]


# ---------------------------------------------------------------------------
# Normalisering
# ---------------------------------------------------------------------------

def normalize_article(art: Any) -> str:
    """
    Normaliserar artikelnummer så att "436801", "0436801" och "00436801"
    ger samma nyckel ("0436801"). Rexel använder sjusiffriga nummer med
    inledande nollor. Icke-numeriska artikelnummer returneras trimmade i versaler.
    """
    s = str(art if art is not None else "").strip()
    if not s:
        return ""
    if s.isdigit():
        return s.lstrip("0").zfill(7)
    return s.upper()


def normalize_group(group: Any) -> str:
    """Materialgrupp: trimmad, Unicode NFC och versaler (Å bevaras)."""
    s = unicodedata.normalize("NFC", str(group if group is not None else "")).strip()
    return s.upper()


def decode_bytes(raw: bytes) -> str:
    """
    Avkodar en fil robust: UTF-8 (med/utan BOM) om det är giltig UTF-8,
    annars ISO-8859-1 (latin-1). Rexels rabattbrev är latin-1, GN-listan UTF-8.
    """
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def tenths_to_pct(tenths: int) -> float:
    """795 -> 79.5"""
    return float(Decimal(tenths) / Decimal(10))


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

def parse_discount_lines(text: str) -> Tuple[Dict[str, float], List[str]]:
    """
    Parsar rader på formen "nyckel;rabatt;" till {nyckel: procent}.

    Tolerant mot CRLF/LF, tomma rader, saknat avslutande semikolon och
    mellanslag. Ogiltiga rader hoppas över och rapporteras som varningar
    (rad-nummer och orsak, aldrig rådata). Dubbletter: sista raden gäller.

    Nyckeln returneras i råformat (trimmad). Anroparen normaliserar den.
    """
    result: Dict[str, float] = {}
    warnings: List[str] = []

    for lineno, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.split(";")]
        if len(parts) < 2 or not parts[0] or not parts[1]:
            warnings.append(f"rad {lineno}: saknar nyckel eller rabatt")
            continue
        key, raw_val = parts[0], parts[1]
        # Tillåt "795" och "795,0"/"795.0", men inte negativa/skräp
        if not re.fullmatch(r"\d+(?:[.,]0+)?", raw_val):
            warnings.append(f"rad {lineno}: rabatten är inte ett heltal i tiondels procent")
            continue
        tenths = int(re.split(r"[.,]", raw_val)[0])
        if tenths > MAX_TENTHS:
            warnings.append(f"rad {lineno}: rabatt över 100 % ignorerad")
            continue
        if key in result:
            warnings.append(f"rad {lineno}: dubblett, senaste värdet används")
        result[key] = tenths_to_pct(tenths)

    return result, warnings


def parse_group_discounts(path: PathLike) -> Tuple[Dict[str, float], List[str]]:
    """Läser gruppfilen (materialgrupp;rabatt;) -> ({GRUPP: pct}, varningar)."""
    raw = decode_bytes(Path(path).read_bytes())
    parsed, warnings = parse_discount_lines(raw)
    return {normalize_group(k): v for k, v in parsed.items()}, warnings


def parse_item_discounts(path: PathLike) -> Tuple[Dict[str, float], List[str]]:
    """Läser artikelfilen (artikel;rabatt;) -> ({artikel: pct}, varningar)."""
    raw = decode_bytes(Path(path).read_bytes())
    parsed, warnings = parse_discount_lines(raw)
    return {normalize_article(k): v for k, v in parsed.items()}, warnings


def build_profile(
    group_file: Optional[PathLike] = None,
    item_file: Optional[PathLike] = None,
    wholesaler: str = WHOLESALER_REXEL,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """
    Bygger en normaliserad rabattprofil:

      {
        "schema_version": 1,
        "wholesaler": "rexel",
        "group_discounts": {"18SCI": 79.5, ...},
        "item_discounts": {"2740746": 69.0, ...},
        "source_file": "62006522.txt",           # bara filnamn, ingen sökväg
        "item_source_file": "..._ItemDiscount.txt" | null,
        "imported_at": "2026-12-11T15:00:00+00:00",
        "warnings": ["rad 3: ..."]
      }
    """
    if wholesaler != WHOLESALER_REXEL:
        raise ValueError(f"Grossist '{wholesaler}' stöds inte än (bara 'rexel').")
    if group_file is None and item_file is None:
        raise ValueError("Ange minst en av group_file och item_file.")

    groups: Dict[str, float] = {}
    items: Dict[str, float] = {}
    warnings: List[str] = []

    if group_file is not None:
        groups, w = parse_group_discounts(group_file)
        warnings += [f"gruppfil {x}" for x in w]
    if item_file is not None:
        items, w = parse_item_discounts(item_file)
        warnings += [f"artikelfil {x}" for x in w]

    stamp = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    return {
        "schema_version": SCHEMA_VERSION,
        "wholesaler": wholesaler,
        "group_discounts": dict(sorted(groups.items())),
        "item_discounts": dict(sorted(items.items())),
        "source_file": Path(group_file).name if group_file is not None else None,
        "item_source_file": Path(item_file).name if item_file is not None else None,
        "imported_at": stamp,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# Lagring (utanför git)
# ---------------------------------------------------------------------------

def _check_craftsman_id(craftsman_id: str) -> str:
    cid = str(craftsman_id or "").strip()
    if not _SAFE_ID.match(cid) or ".." in cid:
        raise ValueError(f"Ogiltigt hantverkar-id: {craftsman_id!r}")
    return cid


def profile_path(
    craftsman_id: str,
    wholesaler: str = WHOLESALER_REXEL,
    base_dir: Optional[PathLike] = None,
) -> Path:
    cid = _check_craftsman_id(craftsman_id)
    base = Path(base_dir) if base_dir is not None else CUSTOMERS_DIR
    return base / cid / f"discounts_{wholesaler}.json"


def save_profile(
    craftsman_id: str,
    profile: Dict[str, Any],
    base_dir: Optional[PathLike] = None,
) -> Path:
    path = profile_path(craftsman_id, profile.get("wholesaler", WHOLESALER_REXEL), base_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return path


_PROFILE_CACHE: Dict[Tuple[str, int, int], Optional[Dict[str, Any]]] = {}


def load_profile(
    craftsman_id: Optional[str],
    wholesaler: str = WHOLESALER_REXEL,
    base_dir: Optional[PathLike] = None,
) -> Optional[Dict[str, Any]]:
    """
    Läser hantverkarens rabattprofil, eller None om den saknas/inte kan läsas.
    Cachas per fil och ändringstid.
    """
    if not craftsman_id:
        return None
    try:
        path = profile_path(craftsman_id, wholesaler, base_dir)
        st = path.stat()
    except (ValueError, OSError):
        return None

    key = (str(path), st.st_mtime_ns, st.st_size)
    if key in _PROFILE_CACHE:
        return _PROFILE_CACHE[key]
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = None
    except (OSError, ValueError):
        data = None
    _PROFILE_CACHE.clear()  # håll bara senaste versionen
    _PROFILE_CACHE[key] = data
    return data


# ---------------------------------------------------------------------------
# Nettoberäkning
# ---------------------------------------------------------------------------

def _to_decimal(value: Any) -> Decimal:
    return Decimal(str(value))


def round_money(value: Decimal) -> Decimal:
    """Avrundar till två decimaler, halva uppåt (111,52 inte bankers-avrundat)."""
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def find_discount(
    profile: Optional[Dict[str, Any]],
    article_number: str,
    materialgrupp: Optional[str],
) -> Tuple[float, str]:
    """
    Returnerar (rabatt_pct, källa) där källa är "item", "group" eller "none".
    Artikelrabatt går före grupprabatt. Saknas grupp i brevet -> (0.0, "none").
    """
    if not profile:
        return 0.0, "none"

    items = profile.get("item_discounts") or {}
    art = normalize_article(article_number)
    if art in items:
        return float(items[art]), "item"
    # tolerera profil med råa nycklar
    for k, v in items.items():
        if normalize_article(k) == art:
            return float(v), "item"

    groups = profile.get("group_discounts") or {}
    grp = normalize_group(materialgrupp)
    if grp:
        if grp in groups:
            return float(groups[grp]), "group"
        for k, v in groups.items():
            if normalize_group(k) == grp:
                return float(v), "group"

    return 0.0, "none"


def compute_net(gross: Any, discount_pct: Any) -> float:
    """net = gross * (1 - pct/100), avrundat till 2 decimaler (halva uppåt)."""
    g = _to_decimal(gross)
    p = _to_decimal(discount_pct)
    return float(round_money(g * (Decimal(100) - p) / Decimal(100)))
