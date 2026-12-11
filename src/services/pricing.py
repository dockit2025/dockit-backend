from __future__ import annotations

import json
import sys
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from decimal import Decimal
from typing import Any, Dict, Optional, Tuple

from src.services import rabattbrev
from src.services.favorites import get_favorite_article

# Projektrot, t.ex. D:\dockit-ai
ROOT = Path(__file__).resolve().parents[2]

PRICE_CATALOG_DIR = ROOT / "knowledge" / "catalogs"
PRICE_CATALOG_PRIMARY = PRICE_CATALOG_DIR / "price_catalog.json"  # t.ex. Storel / GN
PRICE_CATALOG_AHLSELL = PRICE_CATALOG_DIR / "price_catalog_ahlsell.json"
MATERIAL_REF_MAP_PATH = ROOT / "knowledge" / "catalogs" / "material_ref_map.json"
CUSTOMERS_DIR = ROOT / "knowledge" / "customers"

LOG_DIR = ROOT / "knowledge" / "logs"
MISSING_PRICES_LOG = LOG_DIR / "missing_prices.jsonl"
MISSING_MATERIAL_MAP_LOG = LOG_DIR / "missing_material_mappings.jsonl"


def _ensure_log_dir() -> None:
    """
    Ser till att loggmappen finns.
    """
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
    except Exception as e:  # noqa: BLE001
        print(f"[pricing] Kunde inte skapa loggmapp {LOG_DIR}: {e}", file=sys.stderr)


def _append_json_line(path: Path, payload: Dict[str, Any]) -> None:
    """
    Skriver en rad JSON till en loggfil (JSON Lines-format).
    En rad per händelse → lättare att analysera i efterhand.
    """
    _ensure_log_dir()
    try:
        with path.open("a", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
            f.write("\n")
    except Exception as e:  # noqa: BLE001
        print(f"[pricing] Kunde inte skriva till logg {path}: {e}", file=sys.stderr)


def _log_missing_price(
    *,
    customer_id: Optional[str],
    article_ref: str,
    article_number: str,
) -> None:
    """
    Loggar att vi inte hittade något pris för en given ref/artikelnummer.
    """
    event = {
        "ts": datetime.utcnow().isoformat() + "Z",
        "type": "missing_price",
        "customer_id": customer_id,
        "article_ref": article_ref,
        "article_number": article_number,
    }
    _append_json_line(MISSING_PRICES_LOG, event)


def _log_missing_material_mapping(
    *,
    material_ref: str,
) -> None:
    """
    Loggar att vi saknar en mapping för ett material_ref i material_ref_map.json
    (dvs vi tvingas anta att material_ref redan är ett artikelnummer).
    """
    event = {
        "ts": datetime.utcnow().isoformat() + "Z",
        "type": "missing_material_mapping",
        "material_ref": material_ref,
    }
    _append_json_line(MISSING_MATERIAL_MAP_LOG, event)


@lru_cache(maxsize=1)
def _load_price_catalog() -> Dict[str, float]:
    """
    Läser in normaliserade prislistor från katalogen knowledge/catalogs
    och returnerar { artikelnummer: gn_pris }.

    Prioritet:

      1) Ahlsell-kontraktsprislista (price_catalog_ahlsell.json) – högst prioritet.
      2) Primär GN-prislista (price_catalog.json, t.ex. Storel) – fyller luckor.
      3) Ev. övriga price_catalog_*.json – fyller ytterligare luckor.

    Kundspecifika prislistor hanteras separat i _load_customer_price_list().
    """
    if not PRICE_CATALOG_DIR.exists():
        print(
            f"[pricing] Hittar inte katalog med prislistor på {PRICE_CATALOG_DIR}",
            file=sys.stderr,
        )
        return {}

    def _load_single_catalog(path: Path) -> Dict[str, float]:
        try:
            with path.open("r", encoding="utf-8") as f:
                data = json.load(f) or []
        except Exception as e:  # noqa: BLE001
            print(f"[pricing] Kunde inte läsa prislista {path}: {e}", file=sys.stderr)
            return {}

        result: Dict[str, float] = {}
        if not isinstance(data, list):
            print(
                f"[pricing] Prislista {path} förväntas vara en lista med rader",
                file=sys.stderr,
            )
            return result

        for row in data:
            if not isinstance(row, dict):
                continue

            art_nr = str(row.get("artikelnummer") or "").strip()
            if not art_nr:
                continue

            price_raw = row.get("gn_pris")
            try:
                price_f = float(price_raw)
            except (TypeError, ValueError):
                continue

            result[art_nr] = price_f

        return result

    merged: Dict[str, float] = {}

    # 1) Ahlsell – kontraktspriser har högst prioritet
    if PRICE_CATALOG_AHLSELL.exists():
        ahlsell = _load_single_catalog(PRICE_CATALOG_AHLSELL)
        merged.update(ahlsell)
        print(
            f"[pricing] Läste in Ahlsell-prislista {PRICE_CATALOG_AHLSELL.name} "
            f"({len(ahlsell)} rader).",
            file=sys.stderr,
        )
    else:
        print(
            f"[pricing] Hittar inte Ahlsell-prislista på {PRICE_CATALOG_AHLSELL}",
            file=sys.stderr,
        )

    # 2) Primära GN-prislistan (Storel) – fyller bara på saknade artiklar
    if PRICE_CATALOG_PRIMARY.exists():
        base = _load_single_catalog(PRICE_CATALOG_PRIMARY)
        added_from_base = 0
        for art_nr, price in base.items():
            if art_nr not in merged:
                merged[art_nr] = price
                added_from_base += 1

        print(
            f"[pricing] Läste in primär prislista {PRICE_CATALOG_PRIMARY.name} "
            f"({len(base)} rader, {added_from_base} nya artiklar).",
            file=sys.stderr,
        )
    else:
        print(
            f"[pricing] Hittar inte primär prislista price_catalog.json på "
            f"{PRICE_CATALOG_PRIMARY}",
            file=sys.stderr,
        )

    # 3) Övriga prislistor som matchar price_catalog_*.json (t.ex. andra leverantörer)
    for extra_path in PRICE_CATALOG_DIR.glob("price_catalog_*.json"):
        # Hoppa över Ahlsell och primärfilen som vi redan har läst
        if extra_path.resolve() in {
            PRICE_CATALOG_PRIMARY.resolve(),
            PRICE_CATALOG_AHLSELL.resolve(),
        }:
            continue

        extra = _load_single_catalog(extra_path)

        added = 0
        for art_nr, price in extra.items():
            if art_nr not in merged:
                merged[art_nr] = price
                added += 1

        print(
            f"[pricing] Läste in extra prislista {extra_path.name} "
            f"({len(extra)} rader, {added} nya artiklar).",
            file=sys.stderr,
        )

    return merged


@lru_cache(maxsize=1)
def _load_material_ref_map() -> Dict[str, str]:
    """
    Läser mappingen Dockit-materialref -> artikelnummer, t.ex.

    {
      "DIMMER-UNIV": "1234567",
      "APPRAM-1FACK": "7654321"
    }
    """
    if not MATERIAL_REF_MAP_PATH.exists():
        return {}

    try:
        with MATERIAL_REF_MAP_PATH.open("r", encoding="utf-8") as f:
            data = json.load(f) or {}
    except Exception as e:  # noqa: BLE001
        print(f"[pricing] Kunde inte läsa material_ref_map.json: {e}", file=sys.stderr)
        return {}

    mapping: Dict[str, str] = {}
    if isinstance(data, dict):
        for ref, art in data.items():
            if ref is None or art is None:
                continue
            mapping[str(ref)] = str(art).strip()

    return mapping


@lru_cache(maxsize=128)
def _load_customer_price_list(customer_id: Optional[str]) -> Dict[str, float]:
    """
    Läser kundspecifik prislista om den finns.

    Struktur:
      knowledge/customers/<customer_id>/price_list.json

    Exempel på innehåll i price_list.json:
    {
      "1234567": 89.50,
      "7654321": 74.25
    }

    Dvs: artikelnummer -> kundens nettopris (exkl. moms).
    """
    if not customer_id:
        return {}

    customer_dir = CUSTOMERS_DIR / str(customer_id)
    price_list_path = customer_dir / "price_list.json"

    if not price_list_path.exists():
        return {}

    try:
        with price_list_path.open("r", encoding="utf-8") as f:
            data = json.load(f) or {}
    except Exception as e:  # noqa: BLE001
        print(
            f"[pricing] Kunde inte läsa kundprislista för {customer_id}: {e}",
            file=sys.stderr,
        )
        return {}

    result: Dict[str, float] = {}
    if isinstance(data, dict):
        for art_nr, price in data.items():
            if art_nr is None or price is None:
                continue
            try:
                result[str(art_nr).strip()] = float(price)
            except (TypeError, ValueError):
                continue

    return result


def _resolve_article_number(
    customer_id: Optional[str],
    material_ref_or_article_ref: str,
) -> str:
    """
    Steg för att hitta vilket artikelnummer vi faktiskt ska slå upp pris för:

    1) Fråga favorites: get_favorite_article(customer_id, material_ref)
       - Om elektriker/kund har valt favoritartikel för just denna materialref
         (t.ex. DIMMER-UNIV), använd det artikelnumret direkt.

    2) Om ingen favorit: använd material_ref_map.json:
         material_ref_map[material_ref] -> artikelnummer

    3) Om fortfarande ingen träff: anta att material_ref_or_article_ref
       redan är ett artikelnummer och använd det rakt av.
       Om värdet inte ser ut som ett rent artikelnummer (bara siffror),
       loggar vi att vi saknar en mapping för denna material_ref.
    """
    material_ref = str(material_ref_or_article_ref)

    # 1) Kundens favoritartikel (om finns)
    try:
        favorite_article = get_favorite_article(customer_id, material_ref)
    except Exception as e:  # noqa: BLE001
        print(
            f"[pricing] Fel vid get_favorite_article({customer_id}, {material_ref}): {e}",
            file=sys.stderr,
        )
        favorite_article = None

    if favorite_article:
        return str(favorite_article).strip()

    # 2) Mapping Dockit-ref -> artikelnummer
    ref_map = _load_material_ref_map()
    mapped = ref_map.get(material_ref)
    if mapped:
        return str(mapped).strip()

    # 3) Fallback: anta att material_ref redan är artikelnummer
    #    Om den INTE är rent numerisk, logga att vi saknar mapping.
    if not material_ref.isdigit():
        _log_missing_material_mapping(material_ref=material_ref)

    return material_ref


def get_price(customer_id: Optional[str], article_ref: str) -> float:
    """
    Hämtar pris (exkl. moms) för en given material-/artikelreferens.

    Prioritetsordning:

      1) Kundens favoritartikel (via favorites.json) styr artikelnumret.
      2) Kundens prislista (price_list.json) styr priset om artikelnumret finns där.
      3) Grossistens prislistor:
         - Ahlsell-kontraktspriser (price_catalog_ahlsell.json)
         - därefter primär GN-prislista / andra leverantörer som fyller luckor.
      4) Om inget pris hittas returneras 0.0, ett fel loggas på stderr,
         och en rad skrivs till missing_prices.jsonl.

    Parametrar:
      customer_id: t.ex. kundens e-post eller namn (samma som övriga systemet använder).
      article_ref: material_ref (t.ex. "DIMMER-UNIV") eller ett artikelnummer.
    """
    if not article_ref:
        return 0.0

    # 1) Hitta vilket artikelnummer vi ska slå upp
    article_number = _resolve_article_number(customer_id, article_ref)

    # 2) Kundspecifik prislista (om finns)
    customer_prices = _load_customer_price_list(customer_id)
    if article_number in customer_prices:
        try:
            return float(customer_prices[article_number])
        except (TypeError, ValueError):
            # Om kundpris är trasigt, fortsätt till grossistpris
            pass

    # 3) Grossistpris (GN-pris) från normaliserade kataloger
    catalog = _load_price_catalog()
    base_price = catalog.get(article_number)
    if base_price is not None:
        try:
            return float(base_price)
        except (TypeError, ValueError):
            pass

    # 4) Inget pris hittades
    print(
        f"[pricing] No price found for ref='{article_ref}' "
        f"(mapped_article_number='{article_number}', customer_id={customer_id}). "
        "Using 0.0.",
        file=sys.stderr,
    )

    _log_missing_price(
        customer_id=customer_id,
        article_ref=article_ref,
        article_number=article_number,
    )

    return 0.0


# ---------------------------------------------------------------------------
# Nettopris per hantverkare (rabattbrev) och påslag
#
# Två identiteter hålls isär genom hela prisflödet:
#   craftsman_id  hantverkaren som äger rabattbrev och påslag (valfritt)
#   customer_id   slutkunden (idag e-post/namn): favoritartiklar och fasta priser
# ---------------------------------------------------------------------------

#: Exakt text som sätts i price_warning när bruttopris används trots att
#: hantverkaren har angetts (rabatt saknas för artikelns materialgrupp m.m.).
PRICE_WARNING_NO_DISCOUNT = "rabatt saknas – kontrollera pris"

#: Exakt text som sätts på offertnivå (price_notice) när hantverkaren saknar rabattbrev.
PRICE_NOTICE_NO_LETTER = "rabattbrev saknas – bruttopriser används"


def price_notice_for(craftsman_id: Optional[str], wholesaler: str = "rexel") -> Optional[str]:
    """
    Notis på offertnivå: PRICE_NOTICE_NO_LETTER om hantverkaren är angiven men
    saknar rabattbrev (profil) för grossisten, annars None.
    Utan craftsman_id returneras None.
    """
    if not craftsman_id:
        return None
    profile = rabattbrev.load_profile(craftsman_id, wholesaler, base_dir=CUSTOMERS_DIR)
    return None if profile is not None else PRICE_NOTICE_NO_LETTER

MARKUP_SETTINGS_FILENAME = "markup.json"
ENV_DEFAULT_MARKUP = "DOCKIT_DEFAULT_MARKUP_PCT"


def _valid_pct(value: Any) -> Optional[float]:
    """0–100 (över 100 kapas till 100, som _apply_markup_to_lines). Annars None = ej satt."""
    if value is None or isinstance(value, bool):
        return None
    try:
        p = float(value)
    except (TypeError, ValueError):
        return None
    if p != p or p < 0:  # NaN eller negativt
        return None
    return min(p, 100.0)


def _load_markup_settings(craftsman_id: Optional[str]) -> Dict[str, Any]:
    """
    HOOK: var hantverkarens påslagsinställningar läses.

    Fil: knowledge/customers/<craftsman_id>/markup.json (ignorerad av git)

      {
        "default_markup_pct": 15,
        "customer_markup_pct": {"kund@example.se": 25}
      }

    Byt ut den här funktionen om inställningarna senare ligger i databasen.
    """
    if not craftsman_id:
        return {}
    try:
        path = rabattbrev.profile_path(craftsman_id, base_dir=CUSTOMERS_DIR).with_name(
            MARKUP_SETTINGS_FILENAME
        )
        if not path.exists():
            return {}
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError):
        return {}


def _global_default_markup_pct() -> Optional[float]:
    """
    HOOK: globalt standardpåslag (settings). Sätts via env DOCKIT_DEFAULT_MARKUP_PCT
    (Settings.default_markup_pct). Inget värde = inget standardpåslag.
    """
    try:
        from src.server.settings.config import settings  # lokal import, tung/valfri

        value = getattr(settings, "default_markup_pct", None)
    except Exception:  # noqa: BLE001
        value = None
    if value is None:
        import os

        value = os.environ.get(ENV_DEFAULT_MARKUP)
    return _valid_pct(value)


def _customer_markup_pct(settings_data: Dict[str, Any], customer_id: Optional[str]) -> Optional[float]:
    if not customer_id:
        return None
    table = settings_data.get("customer_markup_pct")
    if not isinstance(table, dict):
        return None
    wanted = str(customer_id).strip().lower()
    for key, val in table.items():
        if str(key).strip().lower() == wanted:
            return _valid_pct(val)
    return None


def resolve_markup(
    craftsman_id: Optional[str],
    customer_id: Optional[str] = None,
    quote_markup_pct: Any = None,
    quote_markup_scope: Any = None,
) -> Tuple[float, str]:
    """
    Påslag för en materialrad. Den första som är satt gäller:

      1) offertens påslag (quote_markup_pct, bara om scope är "material" eller "all")
      2) slutkundens påslag (markup.json -> customer_markup_pct[customer_id])
      3) standardpåslaget: hantverkarens default_markup_pct i markup.json,
         annars globala settings (Settings.default_markup_pct / env)

    Returnerar (procent, källa) med källa "quote" | "customer" | "default" | "none".
    0 räknas som satt (ett uttryckligt 0 % slår standardpåslaget).
    """
    scope = str(quote_markup_scope or "").strip().lower()
    q = _valid_pct(quote_markup_pct)
    if q is not None and scope in ("material", "all"):
        return q, "quote"

    settings_data = _load_markup_settings(craftsman_id)

    c = _customer_markup_pct(settings_data, customer_id)
    if c is not None:
        return c, "customer"

    d = _valid_pct(settings_data.get("default_markup_pct"))
    if d is None:
        d = _global_default_markup_pct()
    if d is not None:
        return d, "default"

    return 0.0, "none"


def _apply_markup(net: float, markup_pct: Optional[float] = None) -> float:
    """price = net × (1 + påslag/100), avrundat till 2 decimaler. Inget påslag -> net."""
    p = _valid_pct(markup_pct)
    if not p:
        return net
    return float(
        rabattbrev.round_money(
            Decimal(str(net)) * (Decimal(100) + Decimal(str(p))) / Decimal(100)
        )
    )


def get_price_breakdown(
    craftsman_id: Optional[str],
    article_ref: str,
    wholesaler: str = "rexel",
    markup_pct: Optional[float] = None,
    customer_id: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Specificerar priset för en artikel hos en grossist: brutto, rabatt, netto.

    Idag stöds bara wholesaler="rexel". Bruttopriset och materialgruppen
    kommer från Rexels GN-rad (inte från Ahlsell/Storel). Rabatten kommer från
    hantverkarens rabattprofil (knowledge/customers/<craftsman_id>/discounts_rexel.json):

      1) artikelrabatt om den finns          -> discount_source "item"
      2) annars grupprabatt för materialgruppen -> "group"
      3) annars 0 %                          -> "none"

      net = round(gross * (1 - rabatt/100), 2)

    craftsman_id är hantverkaren som äger rabattbrevet (inte slutkunden).
    customer_id (valfri) är slutkunden och används bara för att välja
    kundens favoritartikel när article_ref är en material-ref.
    Saknas profilen blir rabatten 0 och net == gross. Hittas artikeln inte
    i Rexels GN-lista blir found=False och alla priser 0.0.

    markup_pct (valfri) är ett redan upplöst påslag, se resolve_markup().
    Returnerar:
      {wholesaler, article_ref, article_number, found, materialgrupp,
       gross, discount_pct, discount_source, net, has_profile,
       markup_pct, price}
    där price = net efter påslag.
    """
    if wholesaler != "rexel":
        raise ValueError(f"Grossist '{wholesaler}' stöds inte än (bara 'rexel').")

    from src.services import rexel_gn  # lokal import: stora listan laddas först vid behov

    article_number = _resolve_article_number(customer_id, str(article_ref or ""))
    row = rexel_gn.get_rexel_row(article_number) if article_number else None
    profile = rabattbrev.load_profile(
        craftsman_id, wholesaler, base_dir=CUSTOMERS_DIR
    )

    result: Dict[str, Any] = {
        "wholesaler": wholesaler,
        "article_ref": article_ref,
        "article_number": rabattbrev.normalize_article(article_number),
        "found": row is not None,
        "materialgrupp": None,
        "gross": 0.0,
        "discount_pct": 0.0,
        "discount_source": "none",
        "net": 0.0,
        "has_profile": profile is not None,
        "markup_pct": _valid_pct(markup_pct),
        "price": 0.0,
    }
    if row is None:
        return result

    gross = row["gross"]
    pct, source = rabattbrev.find_discount(profile, article_number, row["materialgrupp"])
    net = rabattbrev.compute_net(gross, pct)

    result.update(
        materialgrupp=row["materialgrupp"],
        gross=float(rabattbrev.round_money(gross)),
        discount_pct=pct,
        discount_source=source,
        net=net,
        price=_apply_markup(net, markup_pct),
    )
    return result


def price_quote_line(
    *,
    craftsman_id: Optional[str],
    customer_id: Optional[str],
    article_ref: str,
    quote_markup_pct: Any = None,
    quote_markup_scope: Any = None,
) -> Dict[str, Any]:
    """
    Prissätter en materialrad i en offert när hantverkaren är känd.
    (Utan craftsman_id ska anroparen använda get_price som förut.)

    Prioritet:

      1) Fast pris för slutkunden (customers/<customer_id>/price_list.json)
         -> price_source "customer_fixed". Inget påslag, ingen rabatt.
      2) Rexel: brutto -> hantverkarens rabatt (artikel före grupp) -> netto -> påslag
         -> price_source "rexel_net" när en rabatt hittades,
            "rexel_gross" när ingen rabatt hittades (flaggas, se nedan).
      3) Artikeln finns inte hos Rexel: get_price (Ahlsell/Storel, brutto) + påslag
         -> price_source "catalog_gross" (flaggas).
      4) Inget pris alls -> price_source "missing", pris 0.0.

    Flaggan price_warning är exakt PRICE_WARNING_NO_DISCOUNT när bruttopris
    används utan rabatt trots att hantverkaren HAR ett rabattbrev: gruppen
    saknas i brevet, eller artikeln finns inte hos Rexel. Saknar hantverkaren
    rabattbrev helt (has_profile False) sätts ingen radflagga; då gäller notisen
    på offertnivå, se price_notice_for(). Annars None.

    Returnerar även has_profile (om hantverkaren har ett rabattbrev).

    Påslaget kommer från resolve_markup() (offert -> slutkund -> standard).
    """
    article_number = _resolve_article_number(customer_id, str(article_ref or ""))

    out: Dict[str, Any] = {
        "unit_price_sek": 0.0,
        "price_source": "missing",
        "price_warning": None,
        "article_number": rabattbrev.normalize_article(article_number),
        "wholesaler": None,
        "gross_sek": 0.0,
        "discount_pct": 0.0,
        "discount_source": "none",
        "net_sek": 0.0,
        "markup_pct": 0.0,
        "markup_source": "none",
        "has_profile": rabattbrev.load_profile(
            craftsman_id, "rexel", base_dir=CUSTOMERS_DIR
        ) is not None,
    }

    # 1) Fast pris per slutkund
    fixed = _load_customer_price_list(customer_id).get(article_number)
    if fixed is not None:
        try:
            fixed_f = float(fixed)
        except (TypeError, ValueError):
            fixed_f = None
        if fixed_f is not None:
            out.update(
                unit_price_sek=fixed_f,
                price_source="customer_fixed",
                net_sek=fixed_f,
                markup_source="customer_fixed",
            )
            return out

    markup, markup_source = resolve_markup(
        craftsman_id, customer_id, quote_markup_pct, quote_markup_scope
    )

    # 2) Rexel-brutto + hantverkarens rabatt
    bd = get_price_breakdown(craftsman_id, article_ref, customer_id=customer_id)
    if bd["found"]:
        has_discount = bd["discount_source"] != "none"
        out.update(
            wholesaler=bd["wholesaler"],
            gross_sek=bd["gross"],
            discount_pct=bd["discount_pct"],
            discount_source=bd["discount_source"],
            net_sek=bd["net"],
            price_source="rexel_net" if has_discount else "rexel_gross",
            price_warning=(
                None if (has_discount or not bd["has_profile"]) else PRICE_WARNING_NO_DISCOUNT
            ),
        )
        base_price = bd["net"]
    else:
        # 3) Övriga grossister (brutto). get_price loggar saknade priser.
        base_price = get_price(customer_id, article_ref)
        if base_price > 0:
            out.update(
                wholesaler="catalog",
                gross_sek=base_price,
                net_sek=base_price,
                price_source="catalog_gross",
                price_warning=PRICE_WARNING_NO_DISCOUNT if out["has_profile"] else None,
            )

    if base_price > 0:
        out["unit_price_sek"] = _apply_markup(base_price, markup)
        out["markup_pct"] = markup
        out["markup_source"] = markup_source
    return out
