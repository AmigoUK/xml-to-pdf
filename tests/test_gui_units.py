"""The Units tab, driven through a real window.

State files are pointed at a temp folder inside each snippet, so a run never
reads or writes the developer's own settings.json / unit_factors.json.
"""

import os
import textwrap

import pytest

from conftest import PROJECT_ROOT
from test_gui_config import _run_in_gui

pytestmark = pytest.mark.gui

EXAMPLE = os.path.join(PROJECT_ROOT, "example_invoice.xml")

SETUP = """
from decimal import Decimal
from units import FactorStore, Settings
STATE = sys.argv[2]
app.settings = Settings()
app.settings_file = os.path.join(STATE, "settings.json")
app.factor_store = FactorStore(os.path.join(STATE, "unit_factors.json"))
app._open_xml()
app.update()
tab = app.units_tab
"""


def run(body: str, xml: str, state, *args: str) -> str:
    return _run_in_gui(SETUP + textwrap.dedent(body), xml, str(state), *args)


def test_the_tab_lists_every_line_outside_the_base_units(tmp_path):
    out = run("""
        tab.set_separator(".")
        print("UNITS:", ",".join(r.line.unit for r in tab.rows))
        print("SUMMARY:", tab.summary_label.cget("text"))
        app.tabview.set("Units")
    """, EXAMPLE, tmp_path)
    assert "UNITS: box,box,pkt,box,btl,pcs,box,roll,pcs,bag,box,roll,btl" in out, out
    assert "13 lines need converting" in out, out


def test_nothing_can_be_entered_until_the_separator_is_chosen(tmp_path):
    out = run("""
        print("ROWS:", len(tab.rows))
        print("SAVE:", tab.save_button.cget("state"))
        print("ENTRIES:", {r.factor_entry.cget("state") for r in tab.rows})
        print("SUMMARY:", tab.summary_label.cget("text"))
        tab.set_separator(".")
        print("AFTER:", tab.save_button.cget("state"),
              {r.factor_entry.cget("state") for r in tab.rows})
    """, EXAMPLE, tmp_path)
    assert "ROWS: 13" in out, out
    assert "SAVE: disabled" in out, out
    assert "ENTRIES: {'disabled'}" in out, out
    assert "decimal separator" in out.lower(), out
    assert "AFTER: normal {'normal'}" in out, out


def test_typing_a_factor_shows_the_result(tmp_path):
    out = run("""
        tab.set_separator(".")
        row = tab.rows[0]
        print("BEFORE:", repr(row.result_label.cget("text")))
        row.factor_var.set("12")
        row.base_var.set("szt")
        app.update()
        print("RESULT:", row.result_label.cget("text"))
        row.factor_var.set("abc")
        app.update()
        print("BAD:", row.result_label.cget("text"))
    """, EXAMPLE, tmp_path)
    assert "RESULT: 300 szt x 0.708333" in out, out
    assert "BAD: not a positive number" in out, out


def test_apply_to_all_fills_only_empty_rows_with_the_same_unit(tmp_path):
    out = run("""
        tab.set_separator(".")
        tab.rows[1].factor_var.set("24")
        tab.rows[0].factor_var.set("12")
        tab.rows[0].base_var.set("kg")
        tab.apply_to_all(0)
        app.update()
        print("FACTORS:", "|".join(r.factor_var.get() for r in tab.rows))
        print("BASES:", tab.rows[3].base_var.get(), tab.rows[2].base_var.get())
    """, EXAMPLE, tmp_path)
    # box,box,pkt,box,btl,pcs,box,roll,pcs,bag,box,roll,btl
    assert "FACTORS: 12|24||12|||12||||12||" in out, out
    assert "BASES: kg l" in out, out


def test_saving_writes_the_converted_file_and_remembers(tmp_path):
    target = tmp_path / "out.xml"
    out = run("""
        tab.set_separator(".")
        tab.rows[0].factor_var.set("12")
        tab.rows[0].base_var.set("szt")
        print("MISSING:", len(tab.missing_rows()))
        print("SAVED:", tab.save_to(sys.argv[3]))
        print("STATUS:", app.status_label.cget("text"))
        app._open_xml()
        app.update()
        row = app.units_tab.rows[0]
        print("AGAIN:", row.factor_var.get(), row.base_var.get(), "/", row.note_label.cget("text"))
        print("OTHER:", repr(app.units_tab.rows[1].factor_var.get()))
    """, EXAMPLE, tmp_path, str(target))
    assert "MISSING: 12" in out, out
    assert "SAVED: True" in out, out
    assert "AGAIN: 12 szt / remembered" in out, out
    assert "OTHER: ''" in out, out

    with open(EXAMPLE, "rb") as f:
        original = f.read()
    converted = target.read_bytes()
    assert converted != original
    assert converted == (original
                         .replace(b"<Quantity>25</Quantity>", b"<Quantity>300</Quantity>", 1)
                         .replace(b"<Unit>box</Unit>", b"<Unit>szt</Unit>", 1)
                         .replace(b"<UnitPrice>8.50</UnitPrice>", b"<UnitPrice>0.708333</UnitPrice>", 1))
    assert (tmp_path / "unit_factors.json").is_file()


def test_saving_without_remembering(tmp_path):
    out = run("""
        tab.set_separator(".")
        tab.rows[0].factor_var.set("12")
        tab.remember_var.set(False)
        print("SAVED:", tab.save_to(sys.argv[3]))
        print("AGAIN:", repr(app.units_tab.rows[0].factor_var.get()))
    """, EXAMPLE, tmp_path, str(tmp_path / "out.xml"))
    assert "SAVED: True" in out, out
    assert "AGAIN: ''" in out, out
    assert not (tmp_path / "unit_factors.json").exists()


def test_a_failed_save_reports_and_writes_nothing(tmp_path):
    out = run("""
        tab.set_separator(".")
        print("EMPTY:", tab.save_to(sys.argv[3]))
        tab.rows[0].factor_var.set("12")
        print("ONTO_SOURCE:", tab.save_to(XML))
        print("STATUS:", app.status_label.cget("text"))
    """, EXAMPLE, tmp_path, str(tmp_path / "out.xml"))
    assert "EMPTY: False" in out, out
    assert "ONTO_SOURCE: False" in out, out
    assert "original" in out, out
    assert not (tmp_path / "out.xml").exists()


def test_changing_the_base_units_changes_what_needs_converting(tmp_path):
    out = run("""
        tab.set_separator(".")
        app._set_base_units(["box", " szt ", "SZT"])
        app.update()
        print("UNITS:", ",".join(r.line.unit for r in app.units_tab.rows))
        print("FIELD:", app.base_units_var.get())
        app._set_base_units(["", " "])
        print("KEPT:", app.settings.base_units)
        print("STATUS:", app.status_label.cget("text"))
    """, EXAMPLE, tmp_path)
    assert "UNITS: pkt,btl,pcs,roll,pcs,bag,roll,btl" in out, out
    assert "FIELD: box, szt" in out, out
    assert "KEPT: ['box', 'szt']" in out, out
    assert "at least one base unit" in out, out
    assert '"box"' in (tmp_path / "settings.json").read_text(encoding="utf-8")


def test_the_separator_travels_with_the_config(tmp_path):
    out = run("""
        tab.set_separator(",")
        print("BUILT:", repr(app._build_config().decimal_separator))
        app._on_config_selected("british_english")
        app.update()
        print("PROFILE:", repr(app._build_config().decimal_separator))
        print("MENU:", app.units_tab.separator_menu.get())
    """, EXAMPLE, tmp_path)
    assert "BUILT: ','" in out, out
    assert "PROFILE: ''" in out, out
    assert "MENU: not set" in out, out


def test_an_invoice_already_in_base_units(make_invoice, tmp_path):
    out = run("""
        tab.set_separator(".")
        print("ROWS:", len(tab.rows))
        print("SUMMARY:", tab.summary_label.cget("text"))
        print("SAVE:", tab.save_button.cget("state"))
    """, make_invoice(items=3, item_overrides={"Unit": "kg"}), tmp_path)
    assert "ROWS: 0" in out, out
    assert "Nothing to convert: all 3 lines are already in base units." in out, out
    assert "SAVE: disabled" in out, out


def test_the_number_as_read_is_shown_beside_the_suppliers_text(make_invoice, tmp_path):
    out = run("""
        tab.set_separator(",")
        print("QTY:", tab.rows[0].quantity_label.cget("text"))
        tab.rows[0].factor_var.set("12")
        app.update()
        print("RESULT:", tab.rows[0].result_label.cget("text"))
    """, make_invoice(items=2, item_overrides={"Quantity": "2,000", "UnitPrice": "4,50",
                                              "NetAmount": "9,00"}), tmp_path)
    assert "QTY: 2,000 → 2" in out, out
    assert "RESULT: 24,000 l x 0,375" in out, out


# ── Found in review ──────────────────────────────────────────

def test_a_different_invoice_at_the_same_path_starts_clean(tmp_path):
    """Factors were carried over by line position, onto another product."""
    import shutil
    xml = tmp_path / "invoice.xml"
    shutil.copy(EXAMPLE, xml)
    out = run("""
        tab.set_separator(".")
        tab.rows[0].factor_var.set("12")
        data = open(XML, "rb").read()
        start = data.index(b"<Item>"); end = data.index(b"</Item>") + len(b"</Item>")
        open(XML, "wb").write(data[:start] + data[end:])
        app._open_xml(); app.update()
        row = app.units_tab.rows[0]
        print("FIRST:", row.line.code, repr(row.factor_var.get()))
    """, str(xml), tmp_path)
    assert "FIRST: PW-1042 ''" in out, out


def test_a_cleared_remembered_factor_stays_cleared(tmp_path):
    out = run("""
        tab.set_separator(".")
        tab.rows[0].factor_var.set("12")
        tab.rows[0].base_var.set("szt")
        tab.save_to(sys.argv[3])
        tab = app.units_tab
        print("REMEMBERED:", tab.rows[0].factor_var.get())
        tab.rows[0].factor_var.set("")
        tab.rows[1].factor_var.set("5")
        app.tabview.set("Options"); app.tabview.set("Units"); tab.refresh(); app.update()
        print("AFTER:", repr(tab.rows[0].factor_var.get()), repr(tab.rows[1].factor_var.get()))
        print("MISSING:", len(tab.missing_rows()))
    """, EXAMPLE, tmp_path, str(tmp_path / "out.xml"))
    assert "REMEMBERED: 12" in out, out
    assert "AFTER: '' '5'" in out, out
    assert "MISSING: 12" in out, out


def test_a_wrong_separator_is_visible_on_the_price(tmp_path):
    """8.50 read with a decimal comma must not quietly become 850."""
    out = run("""
        tab.set_separator(",")
        row = tab.rows[0]
        print("PRICE:", row.price_label.cget("text"))
        print("ENTRY:", row.factor_entry.cget("state"))
        print("NOTE:", row.note_label.cget("text"))
        tab.set_separator(".")
        print("OK:", app.units_tab.rows[0].price_label.cget("text"),
              app.units_tab.rows[0].factor_entry.cget("state"))
    """, EXAMPLE, tmp_path)
    assert "PRICE: 8.50" in out, out
    assert "ENTRY: disabled" in out, out
    assert "unit price" in out.lower() and "cannot be read" in out, out
    assert "OK: 8.50 normal" in out, out


def test_a_file_that_fails_to_load_clears_the_tab(tmp_path):
    bad = tmp_path / "bad.xml"
    bad.write_text("<Document><Invoice>", encoding="utf-8")
    out = run("""
        tab.set_separator(".")
        print("BEFORE:", len(tab.rows))
        print("LOADED:", app._load_xml(sys.argv[3]))
        print("AFTER:", len(app.units_tab.rows), app.units_tab.save_button.cget("state"))
        print("SUMMARY:", app.units_tab.summary_label.cget("text"))
    """, EXAMPLE, tmp_path, str(bad))
    assert "BEFORE: 13" in out, out
    assert "LOADED: False" in out, out
    assert "AFTER: 0 disabled" in out, out
    assert "could not be read" in out, out


def test_an_absurd_factor_does_not_leave_a_stale_result(tmp_path):
    out = run("""
        tab.set_separator(".")
        row = tab.rows[0]
        row.factor_var.set("12")
        row.factor_var.set("0.0000000000000000000000000001")
        app.update()
        print("RESULT:", row.result_label.cget("text"))
        print("USABLE:", row.choice())
    """, EXAMPLE, tmp_path)
    assert "300" not in out, out
    assert "USABLE: None" in out, out


def test_notes_for_a_price_that_vanishes_or_is_absent(make_invoice, tmp_path):
    out = run("""
        tab.set_separator(".")
        tab.rows[0].factor_var.set("100000")
        app.update()
        print("NOTE:", tab.rows[0].note_label.cget("text"))
    """, make_invoice(items=2, item_overrides={"UnitPrice": "0.01", "NetAmount": "?"}), tmp_path)
    assert "rounds to zero" in out, out

    out = run("""
        tab.set_separator(".")
        tab.rows[0].factor_var.set("12")
        app.update()
        print("RESULT:", tab.rows[0].result_label.cget("text"))
        print("NOTE:", tab.rows[0].note_label.cget("text"))
    """, make_invoice(items=2, item_overrides={"UnitPrice": ""}), tmp_path)
    assert "RESULT: 12 l" in out, out
    assert "no unit price" in out, out


def test_a_factor_file_that_cannot_be_written_is_reported_as_such(tmp_path):
    (tmp_path / "blocker").write_text("x")
    out = run("""
        tab.set_separator(".")
        app.factor_store = FactorStore(os.path.join(STATE, "blocker", "unit_factors.json"))
        tab.rows[0].factor_var.set("12")
        print("SAVED:", tab.save_to(sys.argv[3]))
        print("STATUS:", app.status_label.cget("text"))
    """, EXAMPLE, tmp_path, str(tmp_path / "out.xml"))
    assert "SAVED: True" in out, out
    assert "not remembered" in out.lower(), out
    assert (tmp_path / "out.xml").is_file()


LAYOUT = textwrap.dedent("""
    tab.set_separator(".")
    app.tabview.set("Units")
    for row in tab.rows:
        row.factor_var.set("12")

    def measure(width):
        app.geometry(f"{width}x720")
        for _ in range(8):
            app.update()
        table = tab.table
        edge = max(w.winfo_x() + w.winfo_width()
                   for row in tab.rows for w in row.widgets if w.winfo_ismapped())
        return table.winfo_width(), edge, tab.rows[0].description_label.winfo_width()
""")


def test_the_description_is_shown_in_full(tmp_path):
    """Reported: a truncated description hid which product the row was."""
    out = run("""
        tab.set_separator(".")
        print("FULL:", all(r.description_label.cget("text") == r.line.name
                           for r in tab.rows))
        print("LONGEST:", max(len(r.line.name) for r in tab.rows))
    """, EXAMPLE, tmp_path)
    assert "FULL: True" in out, out
    assert int(out.split("LONGEST:")[1]) > 20, "the fixture no longer has a long name"


@pytest.mark.parametrize("width", [800, 920, 1400])
def test_the_rows_fit_the_window_at_any_width(tmp_path, width):
    """Reported: the columns ignored the window, so the right-hand ones were
    cut off when it was narrow and the table sat in a corner when it was wide."""
    out = run(LAYOUT + textwrap.dedent(f"""
        table, edge, description = measure({width})
        print("TABLE:", table, "EDGE:", edge)
    """), EXAMPLE, tmp_path)
    table, edge = (int(out.split(key)[1].split()[0]) for key in ("TABLE:", "EDGE:"))
    assert edge <= table, f"rows run {edge - table}px past the table at {width}px"


def test_a_wider_window_gives_the_description_more_room(tmp_path):
    out = run(LAYOUT + textwrap.dedent("""
        print("NARROW:", measure(800)[2])
        print("WIDE:", measure(1400)[2])
        # Long names wrap instead of being cut, so a narrow row is taller.
        app.geometry("800x720")
        for _ in range(8):
            app.update()
        tallest = max(r.description_label.winfo_height() for r in tab.rows)
        print("WRAPPED:", tallest > 30)
    """), EXAMPLE, tmp_path)
    narrow, wide = (int(out.split(key)[1].split()[0]) for key in ("NARROW:", "WIDE:"))
    assert wide > narrow + 200, out
    assert "WRAPPED: True" in out, out
