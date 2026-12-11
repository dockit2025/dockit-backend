#!/usr/bin/env python3
"""
Importerar ett Rexel-rabattbrev för en hantverkare.

  python scripts/import_rabattbrev.py --craftsman robin \
      --group-file /sökväg/62006522.txt [--item-file /sökväg/62006522_ItemDiscount.txt]

Om --item-file saknas letar skriptet efter <gruppfil-stam>_ItemDiscount.txt
bredvid gruppfilen. Resultatet skrivs till
knowledge/customers/<craftsman>/discounts_rexel.json, som är ignorerat av git.
Skriptet skriver aldrig ut rabattvärden, bara antal.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services import rabattbrev  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--craftsman", required=True, help="hantverkar-id, t.ex. robin")
    ap.add_argument("--group-file", required=True, help="Rexel gruppfil (materialgrupp;rabatt;)")
    ap.add_argument("--item-file", help="Rexel artikelfil (artikel;rabatt;)")
    ap.add_argument("--wholesaler", default="rexel")
    ap.add_argument("--base-dir", help="alternativ kundkatalog (standard knowledge/customers)")
    args = ap.parse_args(argv)

    group_file = Path(args.group_file)
    if not group_file.exists():
        print(f"Hittar inte {group_file}", file=sys.stderr)
        return 2

    item_file = Path(args.item_file) if args.item_file else None
    if item_file is None:
        guess = group_file.with_name(group_file.stem + "_ItemDiscount" + group_file.suffix)
        if guess.exists():
            item_file = guess
    elif not item_file.exists():
        print(f"Hittar inte {item_file}", file=sys.stderr)
        return 2

    profile = rabattbrev.build_profile(group_file, item_file, wholesaler=args.wholesaler)
    out = rabattbrev.save_profile(args.craftsman, profile, base_dir=args.base_dir)

    print(f"Sparade {out}")
    print(f"  grupprabatter:   {len(profile['group_discounts'])}")
    print(f"  artikelrabatter: {len(profile['item_discounts'])}")
    print(f"  varningar:       {len(profile['warnings'])}")
    for w in profile["warnings"][:10]:
        print(f"    - {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
