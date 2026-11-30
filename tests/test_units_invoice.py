"""One invoice end to end: which lines need converting, and the file that results."""

import shutil
from dataclasses import replace
from decimal import Decimal

import pytest

from conftest import PROJECT_ROOT
from pdf_renderer import xml_to_pdf
from units import DEFAULT_BASE_UNITS, FactorStore, analyse_invoice, net_drift, preview, save_converted
from xml_parser import InvoiceData

BASE = DEFAULT_BASE_UNITS


@pytest.fixture
def cfg(british_config):
    return replace(british_config, decimal_separator=".")


@pytest.fixture
def store(tmp_path):
    return FactorStore(str(tmp_path / "state" / "unit_factors.json"))


def items(path, cfg):
    inv = InvoiceData(path, header_xpath=cfg.header_xpath, item_xpath=cfg.item_xpath)
    return [(inv.item_val(i, "Quantity"), inv.item_val(i, "Unit"), inv.item_val(i, "UnitPrice"))
            for i in inv.items]


def test_lines_outside_the_base_units_are_listed(make_invoice, cfg, store):
    a = analyse_invoice(make_invoice(items=3), cfg, BASE, store)
    assert [l.unit for l in a.lines] == ["box"] * 3
    assert [l.index for l in a.lines] == [0, 1, 2]
    assert a.base_line_count == 0
    assert a.invoice_number == "INV-TEST"
    assert a.lines[0].code == "PC-0001"
    assert a.lines[0].quantity_value == Decimal("1")
    assert all(l.problem == "" for l in a.lines)


def test_lines_already_in_a_base_unit_are_not(make_invoice, cfg, store):
    a = analyse_invoice(make_invoice(items=3, item_overrides={"Unit": "KG"}), cfg, BASE, store)
    assert a.lines == [] and a.base_line_count == 3


def test_an_invoice_without_lines(make_invoice, cfg, store):
    a = analyse_invoice(make_invoice(items=0), cfg, BASE, store)
    assert a.lines == [] and a.base_line_count == 0


def test_saving_converts_the_chosen_line_only(make_invoice, cfg, store, tmp_path):
    src = make_invoice(items=3)
    with open(src, "rb") as f:
        original = f.read()
    out = str(tmp_path / "out.xml")
    a = analyse_invoice(src, cfg, BASE, store)

    assert save_converted(src, out, cfg, a, {0: (Decimal("12"), "szt")}, store) == 1

    assert items(out, cfg) == [("12", "szt", "0.125"), ("2", "box", "1.50"), ("3", "box", "1.50")]
    with open(src, "rb") as f:
        assert f.read() == original
    with open(out, "rb") as f:
        converted = f.read()
    assert converted == (original
                         .replace(b"<Quantity>1</Quantity>", b"<Quantity>12</Quantity>", 1)
                         .replace(b"<Unit>box</Unit>", b"<Unit>szt</Unit>", 1)
                         .replace(b"<UnitPrice>1.50</UnitPrice>", b"<UnitPrice>0.125</UnitPrice>", 1))


def test_two_lines_with_the_same_unit_take_their_own_factors(make_invoice, cfg, store, tmp_path):
    src, out = make_invoice(items=2), str(tmp_path / "out.xml")
    a = analyse_invoice(src, cfg, BASE, store)
    save_converted(src, out, cfg, a, {0: (Decimal("12"), "szt"), 1: (Decimal("24"), "szt")}, store)
    assert items(out, cfg) == [("12", "szt", "0.125"), ("48", "szt", "0.0625")]


def test_factors_are_remembered_for_the_product(make_invoice, cfg, store, tmp_path):
    src = make_invoice(items=2)
    a = analyse_invoice(src, cfg, BASE, store)
    assert a.lines[0].remembered is None and a.lines[0].can_remember
    save_converted(src, str(tmp_path / "o.xml"), cfg, a, {0: (Decimal("12"), "szt")}, store)

    again = analyse_invoice(src, cfg, BASE, FactorStore(store.path))
    assert again.lines[0].remembered == (Decimal("12"), "szt")
    assert again.lines[1].remembered is None

    other = make_invoice(items=2, header_overrides={"SupplierVatNumber": "GB 999"})
    assert analyse_invoice(other, cfg, BASE, store).lines[0].remembered is None


def test_not_remembering_is_possible(make_invoice, cfg, store, tmp_path):
    src = make_invoice(items=1)
    a = analyse_invoice(src, cfg, BASE, store)
    save_converted(src, str(tmp_path / "o.xml"), cfg, a, {0: (Decimal("12"), "szt")}, None)
    assert analyse_invoice(src, cfg, BASE, FactorStore(store.path)).lines[0].remembered is None


def test_a_remembered_unit_that_is_no_longer_base_is_not_offered(make_invoice, cfg, store, tmp_path):
    src = make_invoice(items=1)
    a = analyse_invoice(src, cfg, BASE, store)
    save_converted(src, str(tmp_path / "o.xml"), cfg, a, {0: (Decimal("12"), "szt")}, store)
    assert analyse_invoice(src, cfg, ["l", "m", "kg"], store).lines[0].remembered is None


def test_the_same_product_twice_remembers_the_last_factor(make_invoice, cfg, store, tmp_path):
    src = make_invoice(items=2, item_overrides={"ProductCode": "SAME"})
    a = analyse_invoice(src, cfg, BASE, store)
    save_converted(src, str(tmp_path / "o.xml"), cfg, a,
                   {0: (Decimal("12"), "szt"), 1: (Decimal("24"), "szt")}, store)
    assert items(str(tmp_path / "o.xml"), cfg)[0][0] == "12"
    assert store.get("GB 111", "SAME", "box") == (Decimal("24"), "szt")


def test_supplier_key_falls_back_to_the_name(make_invoice, cfg, store):
    a = analyse_invoice(make_invoice(items=1, header_overrides={"SupplierVatNumber": ""}),
                        cfg, BASE, store)
    assert a.supplier_key == "Test Supplier Ltd" and a.lines[0].can_remember

    b = analyse_invoice(make_invoice(items=1, header_overrides={
        "SupplierVatNumber": "", "SupplierName": ""}), cfg, BASE, store)
    assert b.supplier_key == "" and b.lines[0].can_remember is False

    c = analyse_invoice(make_invoice(items=1, item_overrides={"ProductCode": ""}),
                        cfg, BASE, store)
    assert c.lines[0].can_remember is False


def test_nothing_converts_until_the_separator_is_set(make_invoice, british_config, store, tmp_path):
    src = make_invoice(items=2)
    a = analyse_invoice(src, british_config, BASE, store)
    assert len(a.lines) == 2 and all("separator" in l.problem for l in a.lines)
    assert a.lines[0].quantity_value is None
    with pytest.raises(ValueError):
        save_converted(src, str(tmp_path / "o.xml"), british_config, a,
                       {0: (Decimal("12"), "szt")}, store)
    assert not (tmp_path / "o.xml").exists()


def test_an_unreadable_quantity_blocks_its_line(make_invoice, cfg, store, tmp_path):
    src = make_invoice(items=1, item_overrides={"Quantity": "abc"})
    a = analyse_invoice(src, cfg, BASE, store)
    assert "quantity" in a.lines[0].problem.lower()
    with pytest.raises(ValueError):
        save_converted(src, str(tmp_path / "o.xml"), cfg, a, {0: (Decimal("12"), "szt")}, store)


def test_an_unreadable_price_blocks_its_line_but_a_blank_one_does_not(make_invoice, cfg, store, tmp_path):
    bad = analyse_invoice(make_invoice(items=1, item_overrides={"UnitPrice": "n/a"}), cfg, BASE, store)
    assert "price" in bad.lines[0].problem.lower()

    src = make_invoice(items=1, item_overrides={"UnitPrice": ""})
    a = analyse_invoice(src, cfg, BASE, store)
    assert a.lines[0].problem == ""
    save_converted(src, str(tmp_path / "o.xml"), cfg, a, {0: (Decimal("12"), "szt")}, store)
    assert items(str(tmp_path / "o.xml"), cfg) == [("12", "szt", "")]


def test_decimal_comma_invoice(make_invoice, british_config, store, tmp_path):
    cfg = replace(british_config, decimal_separator=",")
    src = make_invoice(items=1, item_overrides={"Quantity": "2,000", "UnitPrice": "4,50"})
    a = analyse_invoice(src, cfg, BASE, store)
    assert a.lines[0].quantity_value == Decimal("2")
    save_converted(src, str(tmp_path / "o.xml"), cfg, a, {0: (Decimal("12"), "szt")}, store)
    assert items(str(tmp_path / "o.xml"), cfg) == [("24,000", "szt", "0,375")]


def test_choices_must_be_for_listed_lines_and_base_units(make_invoice, cfg, store, tmp_path):
    src, out = make_invoice(items=1), str(tmp_path / "o.xml")
    a = analyse_invoice(src, cfg, BASE, store)
    for choices in ({}, {5: (Decimal("12"), "szt")}, {0: (Decimal("12"), "crate")},
                    {0: (Decimal("0"), "szt")}):
        with pytest.raises(ValueError):
            save_converted(src, out, cfg, a, choices, store)
    assert not (tmp_path / "o.xml").exists()
    assert store.get("GB 111", "PC-0001", "box") is None


def test_a_file_changed_after_analysis_is_not_rewritten(make_invoice, cfg, store, tmp_path):
    src = make_invoice(items=1)
    a = analyse_invoice(src, cfg, BASE, store)
    with open(src, "rb") as f:
        data = f.read()
    with open(src, "wb") as f:
        f.write(data.replace(b"<Quantity>1</Quantity>", b"<Quantity>7</Quantity>"))
    with pytest.raises(ValueError, match="changed"):
        save_converted(src, str(tmp_path / "o.xml"), cfg, a, {0: (Decimal("12"), "szt")}, store)
    assert not (tmp_path / "o.xml").exists()
    assert store.get("GB 111", "PC-0001", "box") is None


def test_preview_and_net_drift(make_invoice, cfg, store):
    a = analyse_invoice(make_invoice(items=2), cfg, BASE, store)
    line = a.lines[1]                       # 2 box x 1.50 = 3.00
    c = preview(line, Decimal("12"), "szt", ".")
    assert (c.quantity, c.unit, c.unit_price) == ("24", "szt", "0.125")
    assert net_drift(line, c, ".") == Decimal("0")

    drifting = analyse_invoice(make_invoice(items=1, item_overrides={
        "Quantity": "3", "UnitPrice": "0.10", "NetAmount": "0.35"}), cfg, BASE, store).lines[0]
    c = preview(drifting, Decimal("7"), "szt", ".")
    assert net_drift(drifting, c, ".") > Decimal("0.005")

    no_net = analyse_invoice(make_invoice(items=1, item_overrides={"NetAmount": "?"}),
                             cfg, BASE, store).lines[0]
    assert net_drift(no_net, preview(no_net, Decimal("2"), "szt", "."), ".") is None


def test_the_converted_example_invoice_still_renders(tmp_path, store, fonts_dir, british_config):
    cfg = replace(british_config, decimal_separator=".")
    src = str(tmp_path / "example_invoice.xml")
    shutil.copy(f"{PROJECT_ROOT}/example_invoice.xml", src)
    a = analyse_invoice(src, cfg, BASE, store)
    assert {"box", "pkt"} <= {l.unit for l in a.lines}
    assert all(l.problem == "" for l in a.lines), [l.problem for l in a.lines]

    out = str(tmp_path / "converted.xml")
    n = save_converted(src, out, cfg, a, {l.index: (Decimal("12"), "szt") for l in a.lines}, store)
    assert n == len(a.lines)
    assert analyse_invoice(out, cfg, BASE, store).lines == []
    pdf = xml_to_pdf(out, str(tmp_path / "converted.pdf"), font_dir=fonts_dir, mapping_config=cfg)
    assert pdf.endswith("converted.pdf")


# ── Found in review ──────────────────────────────────────────

def test_an_unmapped_unit_price_blocks_conversion(make_invoice, cfg, store):
    """Unmapped is not "this line has no price": the quantity would be
    multiplied while the old per-box price stayed in the file."""
    mappings = dict(cfg.mappings)
    del mappings["item_unit_price"]
    a = analyse_invoice(make_invoice(items=2), replace(cfg, mappings=mappings), BASE, store)
    assert all("unit price" in l.problem.lower() for l in a.lines)


def test_lines_swapped_after_analysis_are_not_converted(make_invoice, cfg, store, tmp_path):
    src = make_invoice(items=2, item_overrides={"Quantity": "10", "UnitPrice": "5.00"})
    a = analyse_invoice(src, cfg, BASE, store)
    with open(src, "rb") as f:
        data = f.read()
    swapped = (data.replace(b"PC-0001", b"PC-TEMP").replace(b"PC-0002", b"PC-0001")
               .replace(b"PC-TEMP", b"PC-0002"))
    assert swapped != data
    with open(src, "wb") as f:
        f.write(swapped)
    with pytest.raises(ValueError, match="changed"):
        save_converted(src, str(tmp_path / "o.xml"), cfg, a, {0: (Decimal("12"), "szt")}, store)
    assert not (tmp_path / "o.xml").exists()


def test_a_factor_file_that_cannot_be_written_does_not_fail_the_save(make_invoice, cfg, tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where a folder is needed")
    store = FactorStore(str(blocker / "unit_factors.json"))
    src, out = make_invoice(items=1), tmp_path / "o.xml"
    a = analyse_invoice(src, cfg, BASE, store)
    assert save_converted(src, str(out), cfg, a, {0: (Decimal("12"), "szt")}, store) == 1
    assert out.is_file()
    assert "not saved" in store.error.lower() or "could not" in store.error.lower()
