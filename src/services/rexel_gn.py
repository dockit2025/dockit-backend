"""
Läser Rexels fulla GN-lista (bruttopriser) och ger artikelnummer ->
{gross, materialgrupp, benamning, enhet}.

Format (semikolonseparerat, UTF-8, CRLF, ev. rubrikrad):

  Artikelnummer;Benämning;Enhet;Materialgrupp;GN-pris;Prisdatum;ALEM;Lagerförd;Status

GN-pris har decimalkomma. Hela listan behövs för nettopris, eftersom
materialgruppen (som styr rabatten) måste komma från Rexels GN-rad.
price_catalog_rexel.json (bara artiklar som saknas hos Ahlsell/Storel) används
som reserv och har samma fält.

Sökväg (första som finns):
  1) miljövariabeln DOCKIT_REXEL_GN_PATH
  2) senaste knowledge/catalogs/raw/Rexel_GN_*.txt   (ignorerad av git)
  3) knowledge/catalogs/price_catalog_rexel.json     (reserv, ofullständig)
"""

from __future__ import annotations

import json
import os
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from src.services.rabattbrev import decode_bytes, normalize_article

ROOT = Path(__file__).resolve().parents[2]
CATALOG_DIR = ROOT / "knowledge" / "catalogs"
RAW_DIR = CATALOG_DIR / "raw"
REXEL_JSON = CATALOG_DIR / "price_catalog_rexel.json"

RexelRow = Dict[str, Any]


def parse_gn_decimal(s: str) -> Optional[Decimal]:
    s = (s or "").strip().replace("\xa0", "").replace(" ", "")
    if not s:
        return None
    try:
        return Decimal(s.replace(",", "."))
    except InvalidOperation:
        return None


def parse_gn_text(text: str) -> Dict[str, RexelRow]:
    rows: Dict[str, RexelRow] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        p = line.split(";")
        if len(p) < 5:
            continue
        gross = parse_gn_decimal(p[4])
        if gross is None:  # rubrikrad eller skräp
            continue
        art = normalize_article(p[0])
        if not art:
            continue
        rows[art] = {
            "gross": gross,
            "materialgrupp": p[3].strip(),
            "benamning": p[1].strip(),
            "enhet": p[2].strip(),
        }
    return rows


def load_gn_txt(path: Path) -> Dict[str, RexelRow]:
    return parse_gn_text(decode_bytes(Path(path).read_bytes()))


def load_gn_json(path: Path) -> Dict[str, RexelRow]:
    rows: Dict[str, RexelRow] = {}
    data = json.loads(Path(path).read_text(encoding="utf-8")) or []
    for r in data:
        if not isinstance(r, dict):
            continue
        gross = parse_gn_decimal(str(r.get("gn_pris", "")))
        art = normalize_article(r.get("artikelnummer"))
        if gross is None or not art:
            continue
        rows[art] = {
            "gross": gross,
            "materialgrupp": str(r.get("materialgrupp") or "").strip(),
            "benamning": str(r.get("benamning") or "").strip(),
            "enhet": str(r.get("enhet") or "").strip(),
        }
    return rows


def find_gn_source() -> Optional[Path]:
    env = os.environ.get("DOCKIT_REXEL_GN_PATH")
    if env and Path(env).exists():
        return Path(env)
    if RAW_DIR.exists():
        cands = sorted(RAW_DIR.glob("Rexel_GN_*.txt"))
        if cands:
            return cands[-1]
    if REXEL_JSON.exists():
        return REXEL_JSON
    return None


_CACHE: Dict[Tuple[str, int], Dict[str, RexelRow]] = {}


def load_rexel_gn(path: Optional[Path] = None) -> Dict[str, RexelRow]:
    """Laddar (och cachar per fil + ändringstid) Rexels GN-lista."""
    src = Path(path) if path else find_gn_source()
    if src is None or not src.exists():
        print("[rexel_gn] Hittar ingen Rexel GN-lista.", file=sys.stderr)
        return {}
    key = (str(src), src.stat().st_mtime_ns)
    if key not in _CACHE:
        rows = load_gn_json(src) if src.suffix.lower() == ".json" else load_gn_txt(src)
        _CACHE.clear()
        _CACHE[key] = rows
        print(f"[rexel_gn] Läste in {len(rows)} artiklar från {src.name}.", file=sys.stderr)
    return _CACHE[key]


def get_rexel_row(article_number: str, path: Optional[Path] = None) -> Optional[RexelRow]:
    return load_rexel_gn(path).get(normalize_article(article_number))
