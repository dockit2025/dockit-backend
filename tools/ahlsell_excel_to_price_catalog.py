"""
Konverterar Ahlsells EL_Excel.xlsx till den slimmade, delade prislistan
knowledge/catalogs/price_catalog_ahlsell_parts/part-N.json
(format "dockit-catalog-slim-v1", se src/services/catalog_io.py).

Bara artikelnummer, GN-pris (GNP), benämning, materialklass och enhet sparas.
Listan delas i filer om högst --max-part-bytes (standard 2,8 MB) så att varje
fil går att pusha och läsa. Priserna är GN (brutto).

  python tools/ahlsell_excel_to_price_catalog.py --input EL_Excel.xlsx \
      --output-dir knowledge/catalogs/price_catalog_ahlsell_parts
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.catalog_io import AHLSELL_COLUMNS, SLIM_FORMAT  # noqa: E402

DEFAULT_OUT = ROOT / "knowledge" / "catalogs" / "price_catalog_ahlsell_parts"
# Små delar: GitHub-kopplingen avvisar request-kroppar över ca 4-5 MB (HTTP 413).
DEFAULT_MAX_PART_BYTES = 2_800_000


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", required=True, help="Sökväg till EL_Excel.xlsx från Ahlsell")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUT), help="Katalog för part-N.json")
    parser.add_argument("--max-part-bytes", type=int, default=DEFAULT_MAX_PART_BYTES)
    return parser.parse_args()


def _num(v: float):
    """Heltalspriser skrivs som heltal (210 i stället för 210.0). Samma värde."""
    return int(v) if float(v).is_integer() else v


def read_rows(input_path: Path):
    try:
        from openpyxl import load_workbook
    except ImportError:
        print("Du måste installera openpyxl först, t.ex.:  pip install openpyxl", file=sys.stderr)
        sys.exit(1)
    wb = load_workbook(input_path, read_only=True, data_only=True)
    ws = wb["Excel"] if "Excel" in wb.sheetnames else wb[wb.sheetnames[0]]
    rows_iter = ws.iter_rows(values_only=True)
    header = next(rows_iter)
    col_map = {str(n).strip(): i for i, n in enumerate(header) if isinstance(n, str) and n.strip()}
    required = ["Artikelnr", "GNP", "Benämning", "Materialklass", "Enhet"]
    missing = [c for c in required if c not in col_map]
    if missing:
        raise SystemExit(f"Saknar kolumner: {', '.join(missing)}. Hittade: {', '.join(col_map)}")

    skipped = 0
    out = []
    for row in rows_iter:
        if row is None:
            continue
        art = row[col_map["Artikelnr"]] if col_map["Artikelnr"] < len(row) else None
        gnp = row[col_map["GNP"]] if col_map["GNP"] < len(row) else None
        if art is None or gnp is None:
            skipped += 1
            continue
        try:
            price = float(gnp)
        except (TypeError, ValueError):
            skipped += 1
            continue

        def cell(name):
            i = col_map[name]
            v = row[i] if i < len(row) else None
            return str(v).strip() if v is not None else ""

        out.append([str(art).strip(), _num(price), cell("Benämning"), cell("Materialklass"), cell("Enhet")])
    return out, skipped


def split_parts(rows, max_bytes: int):
    """Delar raderna i grupper vars serialiserade storlek är högst max_bytes."""
    parts, cur, size = [], [], 0
    for r in rows:
        line = json.dumps(r, ensure_ascii=False, separators=(",", ":"))
        n = len(line.encode("utf-8")) + 2
        if cur and size + n > max_bytes:
            parts.append(cur)
            cur, size = [], 0
        cur.append(line)
        size += n
    if cur:
        parts.append(cur)
    return parts


def write_parts(rows, out_dir: Path, max_bytes: int = DEFAULT_MAX_PART_BYTES):
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("part-*.json"):
        old.unlink()
    parts = split_parts(rows, max_bytes)
    written = []
    for i, lines in enumerate(parts, start=1):
        head = json.dumps(
            {"format": SLIM_FORMAT, "wholesaler": "ahlsell", "part": i, "parts": len(parts), "columns": AHLSELL_COLUMNS},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        # Rubrik utan avslutande "}", därefter en rad per artikel
        text = head[:-1] + ',"rows":[\n' + ",\n".join(lines) + "\n]}\n"
        path = out_dir / f"part-{i}.json"
        path.write_text(text, encoding="utf-8", newline="\n")
        written.append(path)
    return written


def main() -> None:
    args = parse_args()
    input_path = Path(args.input)
    if not input_path.exists():
        print(f"Hittar inte input-fil: {input_path}", file=sys.stderr)
        sys.exit(1)

    print(f"Läser Excel-fil: {input_path}")
    rows, skipped = read_rows(input_path)
    written = write_parts(rows, Path(args.output_dir), args.max_part_bytes)
    print(f"Rader exporterade: {len(rows)} (hoppade över {skipped})")
    for p in written:
        print(f"  {p} ({p.stat().st_size} byte)")


if __name__ == "__main__":
    main()
