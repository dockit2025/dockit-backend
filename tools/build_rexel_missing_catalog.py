"""
Bygger knowledge/catalogs/price_catalog_rexel.json: bara de Rexel-artiklar som
SAKNAS i Ahlsell- och Storel-listorna (get_price läser Rexel sist, så övriga
rader vore bara dubbletter). Räkna om den här varje gång Ahlsell-listan byts.

  python tools/build_rexel_missing_catalog.py \
      --gn-txt knowledge/catalogs/raw/Rexel_GN_20261210.txt

Priserna är GN (brutto). Utdata är kompakt JSON, en lista med
{artikelnummer, benamning, enhet, materialgrupp, gn_pris}.
"""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services import catalog_io  # noqa: E402
from src.services.rabattbrev import decode_bytes  # noqa: E402
from src.services.rexel_gn import parse_gn_decimal  # noqa: E402

CATALOGS = ROOT / "knowledge" / "catalogs"


def _unescape_xlsx(s: str) -> str:
    """Excel-export skriver kontrolltecken som _x001A_; gör om till tecknet."""
    return re.sub(r"_x([0-9A-Fa-f]{4})_", lambda m: chr(int(m.group(1), 16)), s)


def read_gn_rows(path: Path):
    """Rexel GN-txt (semikolon, decimalkomma, ev. rubrikrad) -> lista av dict-rader."""
    rows = []
    for line in decode_bytes(Path(path).read_bytes()).splitlines():
        p = line.split(";")
        if len(p) < 5:
            continue
        price = parse_gn_decimal(p[4])
        if price is None or not p[0].strip():  # rubrikrad eller skräp
            continue
        rows.append(
            {
                "artikelnummer": p[0].strip(),
                "benamning": _unescape_xlsx(p[1]),
                "enhet": p[2],
                "materialgrupp": p[3],
                "gn_pris": float(price),
            }
        )
    return rows


def build_missing(gn_rows, have_numbers):
    """Bara rader vars artikelnummer inte finns i have_numbers."""
    return [r for r in gn_rows if r["artikelnummer"] not in have_numbers]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gn-txt", required=True)
    ap.add_argument("--catalog-dir", default=str(CATALOGS))
    ap.add_argument("--output", default=None, help="standard: <catalog-dir>/price_catalog_rexel.json")
    args = ap.parse_args(argv)

    cat = Path(args.catalog_dir)
    out_path = Path(args.output) if args.output else cat / "price_catalog_rexel.json"

    have = {str(r.get("artikelnummer") or "").strip() for r in catalog_io.load_ahlsell_rows(cat)}
    storel = cat / "price_catalog.json"
    if storel.exists():
        have |= {str(r.get("artikelnummer") or "").strip() for r in catalog_io.load_catalog_file(storel)}

    gn_rows = read_gn_rows(Path(args.gn_txt))
    missing = build_missing(gn_rows, have)
    out_path.write_text(
        json.dumps(missing, ensure_ascii=False, separators=(",", ":")), encoding="utf-8", newline="\n"
    )
    print(f"Rexel GN-rader: {len(gn_rows)}; saknas hos Ahlsell/Storel: {len(missing)} -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
