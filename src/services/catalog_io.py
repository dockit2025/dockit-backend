"""
Läsning av prislistor i knowledge/catalogs.

Två format stöds:

1) Klassiskt (lista av dict-rader), t.ex. price_catalog.json och price_catalog_rexel.json:
     [{"artikelnummer": "0436801", "gn_pris": 63.5, "benamning": "...", "enhet": "M", ...}, ...]

2) Slimmat, delat i delar ("shards") för att varje fil ska vara liten nog att
   pushas och läsas (Ahlsell-listan, knowledge/catalogs/price_catalog_ahlsell_parts/):
     {"format": "dockit-catalog-slim-v1", "wholesaler": "ahlsell",
      "part": 1, "parts": 2,
      "columns": ["artikelnummer", "gn_pris", "benamning", "materialklass", "enhet"],
      "rows": [["0018200", 215, "FXQJ ...", "QA0700", "M"], ...]}

Båda ger samma dict-rader till anroparen. Alla priser är GN (brutto).

Ahlsell: load_ahlsell_rows() läser delarna om de finns och är kompletta, annars den
gamla enfilen price_catalog_ahlsell.json (bakåtkompatibelt). Är delarna
ofullständiga och enfilen saknas används de delar som finns, med varning.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
CATALOG_DIR = ROOT / "knowledge" / "catalogs"

SLIM_FORMAT = "dockit-catalog-slim-v1"
AHLSELL_COLUMNS = ["artikelnummer", "gn_pris", "benamning", "materialklass", "enhet"]
AHLSELL_PARTS_DIRNAME = "price_catalog_ahlsell_parts"
AHLSELL_PARTS_GLOB = "part-*.json"
AHLSELL_LEGACY_FILENAME = "price_catalog_ahlsell.json"


def _err(msg: str) -> None:
    print(f"[catalog_io] {msg}", file=sys.stderr)


def expand_slim(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Slimmat objekt -> lista av dict-rader."""
    cols = data.get("columns")
    rows = data.get("rows")
    if not isinstance(cols, list) or not isinstance(rows, list) or not cols:
        raise ValueError("slimmad prislista saknar columns/rows")
    out: List[Dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, list):
            continue
        out.append(dict(zip(cols, row)))
    return out


def load_catalog_file(path: Path) -> List[Dict[str, Any]]:
    """
    Läser en prislista (klassisk eller slimmad) och returnerar dict-rader.
    Kastar undantag vid ogiltig JSON; anroparen avgör hur fel hanteras.
    """
    with Path(path).open("r", encoding="utf-8") as f:
        data = json.load(f) or []
    if isinstance(data, dict) and data.get("format") == SLIM_FORMAT:
        return expand_slim(data)
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    raise ValueError("prislistan förväntas vara en lista med rader")


def ahlsell_parts_dir(catalog_dir: Optional[Path] = None) -> Path:
    return (catalog_dir or CATALOG_DIR) / AHLSELL_PARTS_DIRNAME


def ahlsell_available(catalog_dir: Optional[Path] = None) -> bool:
    d = catalog_dir or CATALOG_DIR
    pdir = ahlsell_parts_dir(d)
    if pdir.is_dir() and any(pdir.glob(AHLSELL_PARTS_GLOB)):
        return True
    return (d / AHLSELL_LEGACY_FILENAME).exists()


def load_ahlsell_rows(catalog_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """
    Ahlsells prislista som dict-rader. Delarna (price_catalog_ahlsell_parts/part-*.json)
    går före den gamla enfilen price_catalog_ahlsell.json. Saknas delar (färre än
    "parts" anger) skrivs en varning till stderr men övriga rader används.
    Returnerar [] om ingen lista finns eller den inte går att läsa.
    """
    d = catalog_dir or CATALOG_DIR
    pdir = ahlsell_parts_dir(d)
    part_files = sorted(pdir.glob(AHLSELL_PARTS_GLOB)) if pdir.is_dir() else []

    if part_files:
        rows: List[Dict[str, Any]] = []
        seen_parts = set()
        expected = None
        for pf in part_files:
            try:
                with pf.open("r", encoding="utf-8") as f:
                    data = json.load(f)
                if not (isinstance(data, dict) and data.get("format") == SLIM_FORMAT):
                    raise ValueError("okänt format")
                rows.extend(expand_slim(data))
                seen_parts.add(data.get("part"))
                expected = data.get("parts", expected)
            except Exception as e:  # noqa: BLE001
                _err(f"Kunde inte läsa {pf.name}: {e}")
        if expected is not None and len(seen_parts) != expected:
            _err(
                f"Ahlsell-listan är ofullständig: {len(seen_parts)} av {expected} delar lästa."
            )
            legacy = d / AHLSELL_LEGACY_FILENAME
            if legacy.exists():
                _err(f"Använder {AHLSELL_LEGACY_FILENAME} i stället.")
                try:
                    return load_catalog_file(legacy)
                except Exception as e:  # noqa: BLE001
                    _err(f"Kunde inte läsa prislista {legacy}: {e}")
        return rows

    legacy = d / AHLSELL_LEGACY_FILENAME
    if legacy.exists():
        try:
            return load_catalog_file(legacy)
        except Exception as e:  # noqa: BLE001
            _err(f"Kunde inte läsa prislista {legacy}: {e}")
    return []
