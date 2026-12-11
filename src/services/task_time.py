"""
Gemensam beräkning av arbetstid och försäljningslängd.

Tid: setup + tid_per_enhet × antal. Setup räknas en gång per uppgiftsrad,
och bara när antalet är större än 0. Saknat fält är 0.

Material: om sales_length_m är satt är mängden meter, och antal kolli
blir ceil(meter / sales_length_m) med enhet st. Arbetstiden rörs inte.
"""
from __future__ import annotations

import math
from typing import Any, Optional, Tuple


def as_non_negative_float(value: Any, default: float = 0.0) -> float:
    """Tal >= 0. Saknat, ogiltigt, NaN eller negativt ger default."""
    if value is None or value == "":
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number < 0:  # NaN eller negativt
        return default
    return number


def optional_positive_float(value: Any) -> Optional[float]:
    """Tal > 0, eller None om fältet saknas, är ogiltigt eller inte är positivt."""
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number <= 0:
        return None
    return number


def total_task_minutes(
    minutes_per_unit: Any,
    quantity: Any,
    setup_minutes: Any = 0.0,
) -> float:
    """
    Total tid i minuter för en uppgiftsrad.

    setup + per_unit × quantity när quantity > 0, annars 0.
    """
    try:
        qty = float(quantity)
    except (TypeError, ValueError):
        return 0.0
    if qty != qty or qty <= 0:
        return 0.0

    per_unit = as_non_negative_float(minutes_per_unit, 0.0)
    setup = as_non_negative_float(setup_minutes, 0.0)
    return setup + per_unit * qty


def _ceil_pieces(meters: float, sales_length_m: float) -> int:
    """
    ceil(meter / längd), men ett värde som ligger på ett heltal inom flyttalsbrus
    avrundas inte upp till nästa (10 / 2 ska bli 5, inte 6).
    """
    if meters <= 0:
        return 0
    ratio = meters / sales_length_m
    nearest = round(ratio)
    if abs(ratio - nearest) <= 1e-9:
        return int(nearest)
    return int(math.ceil(ratio))


def quantity_for_sales_length(
    meters: Any,
    sales_length_m: Any,
) -> Tuple[float, Optional[str]]:
    """
    Räknar om en metermängd till antal försäljningslängder.

    Returnerar (antal, "st") när sales_length_m är satt och > 0.
    Annars (oförändrad mängd, None) så anroparen behåller tidigare enhet.
    """
    length = optional_positive_float(sales_length_m)
    try:
        meter_qty = float(meters)
    except (TypeError, ValueError):
        meter_qty = 0.0
    if meter_qty != meter_qty:  # NaN
        meter_qty = 0.0

    if length is None:
        return meter_qty, None

    if meter_qty <= 0:
        return 0.0, "st"
    return float(_ceil_pieces(meter_qty, length)), "st"
