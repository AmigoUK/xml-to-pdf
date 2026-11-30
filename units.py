"""
units.py
========
Converting invoice lines into the user's base units: strict number reading,
the arithmetic, the settings and remembered factors, and the analysis of one
invoice. No GUI imports, so everything here is testable without a window.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

import paths
from mapping import MappingConfig
from xml_parser import InvoiceData
from xml_rewrite import Change, unwritable_reasons, write_atomically, write_converted

# ── Base units ────────────────────────────────────────────────────

DEFAULT_BASE_UNITS = ["l", "m", "kg", "szt"]


def _fold(text: str) -> str:
    return (text or "").strip().casefold()


def is_base_unit(unit: str, base_units: list[str]) -> bool:
    """True when *unit* is one of the base units, ignoring case and padding.

    A blank unit is never a base unit: an invoice line without one still needs
    a human to say what it is counted in.
    """
    folded = _fold(unit)
    return bool(folded) and folded in {_fold(b) for b in base_units}


# ── Numbers ───────────────────────────────────────────────────────

DECIMALS = 6
_QUANTUM = Decimal(1).scaleb(-DECIMALS)

# Characters suppliers group thousands with, besides the "other" of , and .
_GROUPING = "    '"
_FACTOR_RE = re.compile(r"[0-9]+\.?[0-9]*|\.[0-9]+")


def _check_separator(decimal_separator: str) -> str:
    if decimal_separator not in (",", "."):
        raise ValueError("the decimal separator is not set for this profile")
    return "." if decimal_separator == "," else ","


def parse_decimal(text: str, decimal_separator: str) -> Decimal:
    """Read a number written with a known decimal separator, exactly.

    Deliberately not pdf_renderer.parse_amount: that one guesses, and reads a
    lone comma followed by three digits as a thousands separator. On a
    decimal-comma invoice "2,000 box" at 12 per box would then be written as
    24000 units instead of 24, with nothing on screen to show it.

    Spaces, apostrophes and the *other* of "," and "." are grouping and are
    dropped. Anything else left over makes the value unreadable (ValueError)
    rather than zero: a conversion built on a misread number is worse than no
    conversion.
    """
    other = _check_separator(decimal_separator)
    cleaned = str(text if text is not None else "").strip()
    sign = "-" if cleaned.startswith("-") else ""
    whole, found, fraction = cleaned[len(sign):].partition(decimal_separator)

    # Grouping has to come in threes. Dropping the other separator wherever it
    # stood read a dot-decimal 8.50 as 850 under a decimal-comma setting, and
    # the wrong setting is exactly the mistake this must make visible.
    group = "[" + re.escape(_GROUPING + other) + "]"
    plain = re.fullmatch(r"[0-9]+", whole)
    grouped = re.fullmatch(rf"[0-9]{{1,3}}(?:{group}[0-9]{{3}})+", whole)
    fraction_ok = re.fullmatch(r"[0-9]*", fraction)
    if (not (plain or grouped or (whole == "" and found)) or not fraction_ok
            or (whole == "" and fraction == "")):
        raise ValueError(f"cannot read {text!r} as a number")
    digits = re.sub(group, "", whole) or "0"
    return Decimal(f"{sign}{digits}.{fraction or '0'}")


def count_decimals(text: str, decimal_separator: str) -> int:
    """How many digits *text* carries after its decimal separator."""
    _check_separator(decimal_separator)
    _, found, tail = str(text or "").strip().rpartition(decimal_separator)
    return sum(ch.isdigit() for ch in tail) if found else 0


def format_decimal(value: Decimal, decimal_separator: str, min_decimals: int = 0) -> str:
    """Write *value* to at most six decimals, the way the supplier writes numbers.

    Trailing zeros go, but never below *min_decimals* — the count the original
    value had — so 8.50 does not turn into 8.5 in a file a strict importer
    reads. No grouping and no exponent are ever written.
    """
    _check_separator(decimal_separator)
    try:
        quantised = value.quantize(_QUANTUM, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        # More digits than Decimal's working precision: not an invoice number.
        raise ValueError("the number is out of range") from None
    if quantised == 0:
        quantised = _QUANTUM * 0  # "-0.000000" would otherwise print its sign
    whole, _, fraction = format(quantised, "f").partition(".")
    fraction = fraction.rstrip("0").ljust(min(max(min_decimals, 0), DECIMALS), "0")
    return whole + (decimal_separator + fraction if fraction else "")


def parse_factor(text: str) -> Decimal:
    """Read what the user typed as a factor: a positive number, comma or dot."""
    cleaned = str(text or "").strip().replace(",", ".")
    if not _FACTOR_RE.fullmatch(cleaned):
        raise ValueError(f"{text!r} is not a positive number")
    factor = Decimal(cleaned)
    if factor <= 0:
        raise ValueError("the factor must be greater than zero")
    return factor


# ── Conversion ────────────────────────────────────────────────────

@dataclass(frozen=True)
class Conversion:
    """One line after conversion: the texts to write and their exact values."""
    quantity: str
    unit: str
    unit_price: str | None
    quantity_value: Decimal
    unit_price_value: Decimal | None


def convert(quantity_text: str, unit_price_text: str | None, factor: Decimal,
            base_unit: str, decimal_separator: str) -> Conversion:
    """Apply ``<unit> = <factor> <base_unit>`` to one line.

    Quantity is multiplied and unit price divided, so quantity x price stays
    what the supplier invoiced up to the sixth decimal. The net amount is not
    an input: it is the supplier's figure and is never rewritten.
    """
    try:
        return _convert(quantity_text, unit_price_text, factor, base_unit,
                        decimal_separator)
    except InvalidOperation:
        raise ValueError("the number is out of range") from None


def _convert(quantity_text, unit_price_text, factor, base_unit, decimal_separator):
    quantity = parse_decimal(quantity_text, decimal_separator) * factor
    quantity_out = format_decimal(quantity, decimal_separator,
                                  count_decimals(quantity_text, decimal_separator))
    quantity_value = parse_decimal(quantity_out, decimal_separator)

    if unit_price_text is None or not str(unit_price_text).strip():
        return Conversion(quantity_out, base_unit, None, quantity_value, None)

    price = parse_decimal(unit_price_text, decimal_separator) / factor
    price_out = format_decimal(price, decimal_separator,
                               count_decimals(unit_price_text, decimal_separator))
    return Conversion(quantity_out, base_unit, price_out, quantity_value,
                      parse_decimal(price_out, decimal_separator))


# ── Stored state ──────────────────────────────────────────────────

def _write_json(path: str, data) -> None:
    """Replace *path* in one step, so a crash mid-write cannot truncate it."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    write_atomically(path, json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8"))


def _read_json(path: str) -> tuple[object, str]:
    """Return (data, error). A missing file is (None, ""), not an error."""
    if not os.path.isfile(path):
        return None, ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f), ""
    except (OSError, ValueError) as exc:
        return None, f"{os.path.basename(path)} could not be read ({exc})"


def clean_base_units(units: list[str]) -> list[str]:
    """Trim, drop blanks and case-insensitive duplicates; at least one must remain."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for unit in units:
        text = str(unit).strip()
        if text and _fold(text) not in seen:
            seen.add(_fold(text))
            cleaned.append(text)
    if not cleaned:
        raise ValueError("at least one base unit is needed")
    return cleaned


@dataclass
class Settings:
    base_units: list[str] = field(default_factory=lambda: list(DEFAULT_BASE_UNITS))
    # Why the file on disk was ignored, if it was. The file itself is left
    # alone until the user saves, so a hand-edited one is never lost silently.
    error: str = ""


def load_settings(path: str | None = None) -> Settings:
    path = path or paths.settings_path()
    data, error = _read_json(path)
    if error:
        return Settings(error=error)
    if data is None:
        return Settings()
    try:
        units = data["base_units"]
        if not isinstance(units, list) or not all(isinstance(u, str) for u in units):
            raise ValueError("base_units must be a list of names")
        return Settings(clean_base_units(units))
    except (KeyError, TypeError, ValueError) as exc:
        return Settings(error=f"{os.path.basename(path)} was ignored ({exc})")


def save_settings(settings: Settings, path: str | None = None) -> None:
    _write_json(path or paths.settings_path(),
                {"base_units": clean_base_units(settings.base_units)})


def factor_key(supplier: str, code: str, unit: str) -> str | None:
    """The key a factor is remembered under, or None when it cannot be.

    A product code alone is not enough: two suppliers reuse the same code for
    different goods, and one product can be invoiced per box one month and per
    packet the next.
    """
    parts = [_fold(supplier), _fold(code), _fold(unit)]
    if not parts[0] or not parts[1]:
        return None
    return "\x1f".join(parts)


class FactorStore:
    """Remembered ``unit = factor base_unit`` per supplier and product code."""

    def __init__(self, path: str | None = None):
        self.path = path or paths.unit_factors_path()
        self.error = ""
        self._factors: dict[str, tuple[Decimal, str]] = {}
        data, self.error = _read_json(self.path)
        if data is None:
            return
        entries = data.get("factors") if isinstance(data, dict) else None
        if not isinstance(entries, dict):
            self.error = f"{os.path.basename(self.path)} was ignored (unexpected layout)"
            return
        for key, entry in entries.items():
            try:
                factor = Decimal(str(entry["factor"]))
                base_unit = str(entry["base_unit"]).strip()
                if factor.is_finite() and factor > 0 and base_unit:
                    self._factors[key] = (factor, base_unit)
            except (KeyError, TypeError, InvalidOperation):
                continue  # one damaged entry must not cost the user the rest

    def get(self, supplier: str, code: str, unit: str) -> tuple[Decimal, str] | None:
        key = factor_key(supplier, code, unit)
        return self._factors.get(key) if key else None

    def set(self, supplier: str, code: str, unit: str, factor: Decimal,
            base_unit: str) -> bool:
        key = factor_key(supplier, code, unit)
        if key is None:
            return False
        self._factors[key] = (factor, base_unit)
        return True

    def save(self) -> None:
        _write_json(self.path, {"factors": {
            key: {"factor": format(factor, "f"), "base_unit": base_unit}
            for key, (factor, base_unit) in sorted(self._factors.items())
        }})
        self.error = ""


# ── One invoice ───────────────────────────────────────────────────

@dataclass
class UnitLine:
    """A line whose unit is not a base unit, as the user is shown it."""
    index: int                       # position among the invoice's line items
    code: str
    name: str
    quantity_text: str               # exactly as the supplier wrote it
    unit: str
    unit_price_text: str
    net_text: str
    quantity_value: Decimal | None   # as read, so a wrong separator is visible
    problem: str                     # "" when the line can be converted
    remembered: tuple[Decimal, str] | None
    can_remember: bool


@dataclass
class InvoiceUnits:
    invoice_number: str
    supplier_key: str
    lines: list[UnitLine]
    base_line_count: int
    base_units: list[str] = field(default_factory=list)


def _matching_base_unit(unit: str, base_units: list[str]) -> str | None:
    """The base unit as spelled in the settings, or None."""
    for base in base_units:
        if _fold(base) == _fold(unit) and _fold(unit):
            return base
    return None


def _line_problem(config: MappingConfig, quantity: str, price: str,
                  unwritable: list[str]) -> str:
    if config.decimal_separator not in (",", "."):
        return "Choose the decimal separator first"
    if not config.get("item_qty") or not config.get("item_unit"):
        return "The quantity and unit fields must be mapped"
    # Not the same as a line without a price: with the slot unmapped the price
    # is in the file under a tag nobody named, and it would stay per box while
    # the quantity became pieces.
    if not config.get("item_unit_price"):
        return "The unit price field must be mapped"
    try:
        parse_decimal(quantity, config.decimal_separator)
    except ValueError:
        return f"The quantity {quantity!r} cannot be read as a number"
    if price.strip():
        try:
            parse_decimal(price, config.decimal_separator)
        except ValueError:
            return f"The unit price {price!r} cannot be read as a number"
    return next((reason for reason in unwritable if reason), "")


def analyse_invoice(xml_path: str, config: MappingConfig, base_units: list[str],
                    store: FactorStore) -> InvoiceUnits:
    """List the lines of an invoice that are not in a base unit.

    Values are read through the same XPaths and tags as the renderer, so the
    line shown here is the line that gets rewritten (invariant 2).
    """
    inv = InvoiceData(xml_path, header_xpath=config.header_xpath,
                      item_xpath=config.item_xpath)

    def header(slot: str) -> str:
        return inv.h(config.get(slot)) if config.get(slot) else ""

    def value(item, slot: str) -> str:
        return inv.item_val(item, config.get(slot)) if config.get(slot) else ""

    supplier = header("supplier_nip") or header("supplier_name")
    qty_tag, unit_tag, price_tag = (config.get("item_qty"), config.get("item_unit"),
                                    config.get("item_unit_price"))

    pending = [(i, item) for i, item in enumerate(inv.items)
               if not is_base_unit(value(item, "item_unit"), base_units)]
    wanted = [(i, tag) for i, _item in pending for tag in (qty_tag, unit_tag, price_tag) if tag]
    reasons = unwritable_reasons(xml_path, config.item_xpath, wanted) if wanted else {}

    lines: list[UnitLine] = []
    for i, item in pending:
        quantity, unit, price = (value(item, "item_qty"), value(item, "item_unit"),
                                 value(item, "item_unit_price"))
        code = value(item, "item_code")
        # A blank price is skipped when converting, so its tag need not be writable.
        tags = [qty_tag, unit_tag] + ([price_tag] if price.strip() else [])
        problem = _line_problem(config, quantity, price,
                                [reasons.get((i, tag), "") for tag in tags if tag])
        try:
            quantity_value = parse_decimal(quantity, config.decimal_separator)
        except ValueError:
            quantity_value = None

        remembered = store.get(supplier, code, unit)
        if remembered is not None:
            # The unit may have been removed from the settings since; offering
            # it would convert into something that is no longer a base unit.
            base = _matching_base_unit(remembered[1], base_units)
            remembered = (remembered[0], base) if base else None

        lines.append(UnitLine(
            index=i, code=code, name=value(item, "item_name"),
            quantity_text=quantity, unit=unit, unit_price_text=price,
            net_text=value(item, "item_net_total"), quantity_value=quantity_value,
            problem=problem, remembered=remembered,
            can_remember=factor_key(supplier, code, unit) is not None,
        ))

    return InvoiceUnits(header("invoice_number"), supplier, lines,
                        len(inv.items) - len(pending), list(base_units))


def preview(line: UnitLine, factor: Decimal, base_unit: str,
            decimal_separator: str) -> Conversion:
    """What *line* becomes with this factor; raises ValueError if it cannot."""
    return convert(line.quantity_text, line.unit_price_text, factor, base_unit,
                   decimal_separator)


def net_drift(line: UnitLine, conversion: Conversion,
              decimal_separator: str) -> Decimal | None:
    """How far new quantity x new price lands from the supplier's net amount.

    Information for the user only. The net amount is the supplier's figure and
    is never corrected; six decimals on the price can still leave a penny.
    """
    if conversion.unit_price_value is None:
        return None
    try:
        net = parse_decimal(line.net_text, decimal_separator)
    except ValueError:
        return None
    return abs(conversion.quantity_value * conversion.unit_price_value - net)


def save_converted(xml_path: str, output_path: str, config: MappingConfig,
                   analysis: InvoiceUnits, choices: dict[int, tuple[Decimal, str]],
                   store: FactorStore | None) -> int:
    """Write the converted copy; return how many lines were converted.

    *choices* maps a line's index to ``(factor, base_unit)``. Lines without a
    choice are written unchanged. Factors are remembered (when *store* is
    given) only after the file was written, so a failed save teaches nothing.
    """
    if not choices:
        raise ValueError("No line has a factor; there is nothing to convert.")
    by_index = {line.index: line for line in analysis.lines}
    changes: list[Change] = []
    chosen: list[tuple[UnitLine, Decimal, str]] = []
    for index in sorted(choices):
        factor, base_unit = choices[index]
        line = by_index.get(index)
        if line is None:
            raise ValueError(f"Line {index + 1} is not waiting for a conversion.")
        if line.problem:
            raise ValueError(f"Line {index + 1} cannot be converted: {line.problem}.")
        if not is_base_unit(base_unit, analysis.base_units):
            raise ValueError(f"{base_unit!r} is not a base unit.")
        if not isinstance(factor, Decimal) or not factor.is_finite() or factor <= 0:
            raise ValueError(f"Line {index + 1}: the factor must be greater than zero.")

        result = preview(line, factor, base_unit, config.decimal_separator)
        changes.append(Change(index, config.get("item_qty"), line.quantity_text, result.quantity))
        changes.append(Change(index, config.get("item_unit"), line.unit, result.unit))
        if result.unit_price is not None:
            changes.append(Change(index, config.get("item_unit_price"),
                                  line.unit_price_text, result.unit_price))
        chosen.append((line, factor, base_unit))

    # The rewriter checks the three values it replaces; two lines can share
    # all three. Check the product too, or a file re-exported in a different
    # order would have one product converted with another's factor.
    current = InvoiceData(xml_path, header_xpath=config.header_xpath,
                          item_xpath=config.item_xpath)
    for line, _factor, _base in chosen:
        item = current.items[line.index] if line.index < len(current.items) else None
        for slot, shown in (("item_code", line.code), ("item_name", line.name)):
            tag = config.get(slot)
            if tag and (item is None or current.item_val(item, tag) != shown):
                raise ValueError(f"The file changed since it was read: line "
                                 f"{line.index + 1} is no longer {shown!r}. "
                                 f"Reload the invoice.")

    write_converted(xml_path, output_path, config.item_xpath, changes)

    if store is not None:
        for line, factor, base_unit in chosen:
            store.set(analysis.supplier_key, line.code, line.unit, factor, base_unit)
        try:
            store.save()
        except OSError as exc:
            # The converted file exists by now; failing here would report a
            # save that did happen as one that did not.
            store.error = f"factors could not be saved ({exc})"
    return len(chosen)
