"""Numbers and conversion arithmetic: strict, exact, and never guessed."""

from decimal import Decimal

import pytest

from units import (
    DEFAULT_BASE_UNITS, convert, count_decimals, format_decimal, is_base_unit,
    parse_decimal, parse_factor,
)


def test_three_decimals_after_a_decimal_comma_are_not_thousands():
    """parse_amount reads this as 2000; a box of 12 would become 24000 units."""
    assert parse_decimal("2,000", ",") == Decimal("2.000")
    assert parse_decimal("2,000", ".") == Decimal("2000")


@pytest.mark.parametrize("text, sep", [
    ("1 234,56", ","), ("1.234,56", ","), ("1 234,56", ","),
    ("1 234,56", ","), ("1,234.56", "."), ("1'234.56", "."),
])
def test_grouped_numbers_read_with_one_setting(text, sep):
    assert parse_decimal(text, sep) == Decimal("1234.56")


def test_sign_and_whitespace():
    assert parse_decimal(" -5 ", ".") == Decimal("-5")
    assert parse_decimal("0", ",") == Decimal("0")


@pytest.mark.parametrize("text, sep", [
    ("", ","), ("   ", ","), ("abc", ","), ("1,2,3", ","), ("12 GBP", "."),
    ("1-2", "."), ("-", "."), (",", ","), ("1e3", "."),
])
def test_unreadable_numbers_raise(text, sep):
    with pytest.raises(ValueError):
        parse_decimal(text, sep)


@pytest.mark.parametrize("sep", ["", ";", None])
def test_an_unset_separator_raises(sep):
    with pytest.raises(ValueError):
        parse_decimal("1", sep)


def test_count_decimals():
    assert count_decimals("8.50", ".") == 2
    assert count_decimals("25", ".") == 0
    assert count_decimals("2,000", ",") == 3
    assert count_decimals("1.234", ",") == 0


@pytest.mark.parametrize("value, sep, minimum, expected", [
    ("0.7083333", ".", 2, "0.708333"),
    ("300", ".", 0, "300"),
    ("10", ",", 2, "10,00"),
    ("0.0000005", ".", 0, "0.000001"),
    ("-0.0000001", ".", 0, "0"),
    ("1234567.5", ",", 0, "1234567,5"),
    ("1E+3", ".", 0, "1000"),
    ("2.5", ".", 9, "2.500000"),
])
def test_format_decimal(value, sep, minimum, expected):
    assert format_decimal(Decimal(value), sep, minimum) == expected


def test_the_worked_example():
    c = convert("25", "8.50", Decimal("12"), "szt", ".")
    assert (c.quantity, c.unit, c.unit_price) == ("300", "szt", "0.708333")
    assert c.quantity_value == Decimal("300")


def test_decimal_comma_invoice_keeps_its_format():
    c = convert("2,50", "4,00", Decimal("4"), "kg", ",")
    assert (c.quantity, c.unit_price) == ("10,00", "1,00")


def test_a_factor_below_one():
    c = convert("500", "0.02", Decimal("0.001"), "kg", ".")
    assert (c.quantity, c.unit_price) == ("0.5", "20.00")


def test_credit_note_quantities_keep_their_sign():
    assert convert("-3", "8.50", Decimal("12"), "szt", ".").quantity == "-36"


@pytest.mark.parametrize("price", [None, "", "  "])
def test_a_line_without_a_unit_price_converts_quantity_only(price):
    c = convert("0", price, Decimal("12"), "szt", ".")
    assert c.quantity == "0"
    assert c.unit_price is None and c.unit_price_value is None


def test_parse_factor():
    assert parse_factor("12") == Decimal("12")
    assert parse_factor(" 0,5 ") == Decimal("0.5")
    assert parse_factor("0.25") == Decimal("0.25")


@pytest.mark.parametrize("text", ["0", "-1", "", "x", "1,2,3", "1.2.3", "nan", "inf"])
def test_a_factor_must_be_a_positive_number(text):
    with pytest.raises(ValueError):
        parse_factor(text)


def test_is_base_unit():
    assert DEFAULT_BASE_UNITS == ["l", "m", "kg", "szt"]
    assert is_base_unit(" KG ", DEFAULT_BASE_UNITS)
    assert not is_base_unit("box", DEFAULT_BASE_UNITS)
    assert not is_base_unit("", DEFAULT_BASE_UNITS)


# ── Found in review ──────────────────────────────────────────

@pytest.mark.parametrize("text, sep", [
    ("8.50", ","),        # a dot-decimal price read with the wrong setting
    ("1.23,5", ","), ("1 23,5", ","), ("12.3456,7", ","), ("1,5.0", "."),
    ("1,2 3", ","), ("٣", "."), ("１２", "."),
])
def test_grouping_must_be_in_threes_and_digits_ascii(text, sep):
    """Dropping the other separator anywhere read 8.50 as 850 without a word."""
    with pytest.raises(ValueError):
        parse_decimal(text, sep)


def test_long_grouped_numbers_still_read():
    assert parse_decimal("1.234.567,8", ",") == Decimal("1234567.8")
    assert parse_decimal("-1 234", ",") == Decimal("-1234")
    assert parse_decimal(",5", ",") == Decimal("0.5")


def test_numbers_out_of_range_raise_value_error():
    with pytest.raises(ValueError):
        convert("1" + "0" * 30, None, Decimal("1"), "szt", ".")
    with pytest.raises(ValueError):
        convert("25", "8.50", Decimal("0.0000000000000000000000000001"), "szt", ".")
