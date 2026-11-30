# Unit Conversion Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let the GUI rewrite a supplier invoice XML so every line is in one of the user's base units, changing only quantity, unit and unit price and leaving every other byte as sent.

**Architecture:** Two GUI-free modules do the work: `units.py` (strict number parsing, conversion arithmetic, settings and remembered factors, invoice analysis) and `xml_rewrite.py` (byte-span substitution in the original file plus a self-check). `gui_units.py` holds the Units tab and the base-unit editor and is wired into `gui.py`. The number format comes from a new `decimal_separator` field on `MappingConfig`.

**Tech Stack:** Python 3.12 standard library only (`decimal`, `xml.parsers.expat`, `xml.etree`, `json`), CustomTkinter for the tab, pytest.

**Spec:** `docs/superpowers/specs/2026-11-30-unit-conversion-design.md`

## Global Constraints

- No new runtime dependency. Flat modules at the repo root, imported as top-level modules.
- Every user-visible string is English. Base unit names are user data.
- `configs/*.json` and `example_invoice.xml` are not edited. Settings and factors live beside the executable (`paths.app_dir()`), never in `configs/`.
- Arithmetic in `decimal.Decimal`; results quantised to 6 places, `ROUND_HALF_UP`.
- `pdf_renderer.parse_amount` is not used for conversion and is not changed.
- Documents with a DOCTYPE are refused before any parsing.
- Net amounts, VAT and invoice totals are never rewritten.
- The source file is never modified; nothing is written without the user pressing Save.
- GUI only in this stage: no CLI flag, no batch.
- Tests first, asserting on written bytes. GUI tests carry the `gui` marker and use `tests/test_gui_config.py::_run_in_gui`.
- Run GUI tests with an interpreter that has `customtkinter`; without it they skip silently.

## Review Focus

1. **The file changes on disk between analysis and Save** — the save must abort with an error, not write a file built from stale positions. (Task 4)
2. **A remembered factor points at a base unit the user has since removed** — the row must come up empty, not pre-filled with a unit that is no longer base. (Task 5)
3. **A value the rewriter cannot substitute safely** (self-closing `<Quantity/>`, a value with child elements) — the row must say it cannot be converted; other rows still save. (Tasks 4, 5)
4. **Negative and zero quantities** (credit notes) — the sign survives conversion; an invoice with no line items shows "nothing to convert" instead of failing. (Tasks 2, 5)
5. **The same product on two lines with two different typed factors** — each line converts with its own factor; the factor remembered is the last line's. (Task 5)

---

### Task 1: `decimal_separator` on mapping profiles

**Files:** Modify `mapping.py` (`MappingConfig`, `load_config`); Test `tests/test_config.py`

**Interfaces — Produces:** `MappingConfig.decimal_separator: str = ""` (allowed `","`, `"."`, `""`).

- [ ] **Step 1: Failing tests** in `tests/test_config.py`
  - `test_decimal_separator_round_trips`: save a config with `decimal_separator=","`, load it, assert `","`.
  - `test_a_profile_without_the_key_loads_as_not_set`: every file in `configs/` loads with `decimal_separator == ""`.
  - `test_an_unknown_separator_loads_as_not_set`: JSON with `"decimal_separator": ";"` loads as `""`.
- [ ] **Step 2:** Run `python3 -m pytest tests/test_config.py -q` — the three fail.
- [ ] **Step 3:** Add the field after `filename_pattern`; `load_config` reads it and maps anything outside `{",", "."}` to `""`. `save_config` needs no change (`asdict`).
- [ ] **Step 4:** Run the file — pass.

### Task 2: Numbers and conversion arithmetic (`units.py`)

**Files:** Create `units.py`; Test `tests/test_units.py`

**Interfaces — Produces:**

```python
DEFAULT_BASE_UNITS = ["l", "m", "kg", "szt"]
DECIMALS = 6
def parse_decimal(text: str, decimal_separator: str) -> Decimal      # ValueError if unreadable
def count_decimals(text: str, decimal_separator: str) -> int
def format_decimal(value: Decimal, decimal_separator: str, min_decimals: int = 0) -> str
def parse_factor(text: str) -> Decimal                               # accepts , or . ; ValueError unless > 0
def is_base_unit(unit: str, base_units: list[str]) -> bool           # trim + casefold
@dataclass(frozen=True)
class Conversion: quantity: str; unit: str; unit_price: str | None; quantity_value: Decimal; unit_price_value: Decimal | None
def convert(quantity_text: str, unit_price_text: str | None, factor: Decimal, base_unit: str, decimal_separator: str) -> Conversion
```

Parsing rule (spec "Reading numbers"): strip whitespace incl. NBSP/narrow NBSP; drop spaces, apostrophes and the *other* of `,`/`.`; the last occurrence of `decimal_separator` is the decimal point, and any earlier occurrence makes the value unreadable; optional leading `-`; anything else left raises `ValueError`. Empty text raises. `decimal_separator` outside `{",", "."}` raises.

Formatting rule: quantise to 6 places `ROUND_HALF_UP`, trim trailing zeros but keep at least `min_decimals`, no exponent, no grouping, `-0` written as `0`.

`convert`: quantity `q*f`, price `p/f`; each formatted with `min_decimals = count_decimals(original)`. `unit_price_text` of `None` or blank gives `unit_price=None`.

- [ ] **Step 1: Failing tests** (`tests/test_units.py`), exact values:
  - `parse_decimal("2,000", ",") == Decimal("2.000")`; `parse_decimal("2,000", ".") == Decimal("2000")`.
  - `"1 234,56"`, `"1.234,56"`, `"1 234,56"` with `","` and `"1,234.56"`, `"1'234.56"` with `"."` all equal `Decimal("1234.56")`.
  - `"-5"` → `Decimal("-5")`; `""`, `"abc"`, `"1,2,3"` with `","`, `"12 GBP"` raise `ValueError`; separator `""` raises.
  - `format_decimal(Decimal("0.7083333"), ".", 2) == "0.708333"`; `(Decimal("300"), ".", 0) == "300"`; `(Decimal("10"), ",", 2) == "10,00"`; `(Decimal("0.0000005"), ".", 0) == "0.000001"`; `(Decimal("-0.0000001"), ".", 0) == "0"`.
  - `convert("25", "8.50", Decimal("12"), "szt", ".")` → quantity `"300"`, unit `"szt"`, unit_price `"0.708333"`.
  - `convert("2,50", "4,00", Decimal("4"), "kg", ",")` → `"10,00"`, `"1,00"`.
  - factor below 1: `convert("500", "0.02", Decimal("0.001"), "kg", ".")` → `"0.5"`, `"20.00"`.
  - `convert("-3", "8.50", Decimal("12"), "szt", ".").quantity == "-36"`; `convert("0", None, ...)` → `"0"`, `unit_price is None`.
  - `parse_factor("12")`, `parse_factor("0,5") == Decimal("0.5")`; `"0"`, `"-1"`, `""`, `"x"` raise.
  - `is_base_unit(" KG ", ["l","m","kg","szt"])` true; `"box"` false; `""` false.
- [ ] **Step 2:** Run — fail (module missing).
- [ ] **Step 3:** Implement the signatures above.
- [ ] **Step 4:** Run — pass.

### Task 3: Settings and remembered factors

**Files:** Modify `paths.py`, `units.py`, `.gitignore`; Test `tests/test_units_store.py`, `tests/test_paths.py`

**Interfaces — Produces:**

```python
# paths.py
def settings_path() -> str        # <app_dir>/settings.json
def unit_factors_path() -> str    # <app_dir>/unit_factors.json
# units.py
@dataclass
class Settings: base_units: list[str]; error: str = ""
def load_settings(path: str | None = None) -> Settings
def save_settings(settings: Settings, path: str | None = None) -> None
def clean_base_units(units: list[str]) -> list[str]     # trim, drop blanks, de-dup case-insensitively, keep order; ValueError if empty
def factor_key(supplier: str, code: str, unit: str) -> str | None   # None if supplier or code blank
class FactorStore:
    error: str
    def __init__(self, path: str | None = None)
    def get(self, supplier: str, code: str, unit: str) -> tuple[Decimal, str] | None
    def set(self, supplier: str, code: str, unit: str, factor: Decimal, base_unit: str) -> bool  # False if no key
    def save(self) -> None
```

A missing file means defaults / empty. A file that is not valid JSON or has the wrong shape sets `.error` to a readable message and behaves as defaults / empty; it is only replaced when `save` is called. Writes go through a temp file and `os.replace`. `factor_key` joins the three parts, each trimmed and casefolded, with `"\x1f"` — JSON layout is the builder's choice.

- [ ] **Step 1: Failing tests** (all against `tmp_path` files):
  - missing settings file → `base_units == ["l","m","kg","szt"]`, `error == ""`.
  - settings round-trip with `["kg","pcs"]`.
  - corrupt settings (`"{not json"`) → defaults, non-empty `error`, file bytes unchanged after `load_settings`.
  - `clean_base_units([" kg ", "KG", "", "szt"]) == ["kg", "szt"]`; `clean_base_units(["", " "])` raises.
  - factor round-trip: `set("GB 111","PC-0001","box",Decimal("12"),"szt")`, `save`, new store `get(...) == (Decimal("12"), "szt")`.
  - key is trimmed and case-insensitive: `get(" gb 111 ", "pc-0001", "BOX")` finds it.
  - different supplier, or different unit → `None`.
  - blank code → `set` returns `False`, nothing stored.
  - corrupt factors file → empty store, non-empty `error`.
  - in `tests/test_paths.py`: both paths are directly inside `app_dir()` and neither is inside any `config_dirs()` entry; with both files present in a temp app dir, `mapping.available_configs()` does not list `settings` or `unit_factors`.
- [ ] **Step 2:** Run — fail.
- [ ] **Step 3:** Implement; add `settings.json` and `unit_factors.json` to `.gitignore`.
- [ ] **Step 4:** Run both files — pass.

### Task 4: Byte-span rewriting (`xml_rewrite.py`)

**Files:** Create `xml_rewrite.py`; Modify `naming.py` (`NameAllocator.allocate`); Test `tests/test_xml_rewrite.py`, `tests/test_naming.py`

**Interfaces — Produces:**

```python
class RewriteError(ValueError)
@dataclass(frozen=True)
class Change: item_index: int; tag: str; old: str; new: str     # old/new are stripped text values
def unwritable_reason(xml_path: str, item_xpath: str, item_index: int, tag: str) -> str   # "" when the value can be replaced
def rewrite_bytes(data: bytes, item_xpath: str, changes: list[Change]) -> bytes
def write_converted(xml_path: str, output_path: str, item_xpath: str, changes: list[Change]) -> None
def suggest_output_path(xml_path: str) -> str                    # <dir>/<stem>_converted.xml, collision-free
# naming.py
NameAllocator.allocate(self, stem: str, extension: str = ".pdf") -> str
```

Algorithm (not determined by the tests alone):

1. Refuse a DOCTYPE with the same check as `xml_parser.parse_invoice_tree` (reuse its regex).
2. Encoding: UTF-16 BOM → `utf-16-le`/`utf-16-be`; UTF-8 BOM → `utf-8`; else the `encoding="…"` of the XML declaration; else `utf-8`. An unknown codec raises `RewriteError`.
3. One `xml.parsers.expat` pass over the bytes records, per element in start order: `start` (index in the start handler), `content_start` (index of the first later event of any kind: character data, comment, CDATA start, PI, child start, or its own end), `end` (index in the end handler), and whether it has child elements. Register handlers for all of those event kinds.
4. `ET.fromstring(data)` then `xml_parser._strip_namespaces`; `list(root.iter())` is in the same start order, so element *i* owns span *i*. Assert the two counts match, else `RewriteError`.
5. Items are `root.findall(item_xpath)`; the field is `item.find(tag)` — the same lookups `InvoiceData` uses (invariant 2).
6. A field is unwritable when: the element is missing, it has child elements, or `content_start == start` (self-closing).
7. Raw content is `data[content_start:end]` decoded. It must equal `leading whitespace + body + trailing whitespace` where the element's stripped text equals `change.old`; otherwise `RewriteError("… changed since it was read")`. If the body starts with `<![CDATA[`, the new body is CDATA (reject `]]>` in the new value); otherwise the new value is escaped with `xml.sax.saxutils.escape`. Encoding failure raises `RewriteError` naming the value and the document encoding.
8. Substitute from the last span to the first.
9. Self-check in `write_converted`: parse input and output with `ET`; same element count; for every element pair, tag, attributes and tail are equal, and text is equal unless the element is a changed one, where the stripped text must equal `change.new`. Then input and output with their changed spans cut out must be byte-identical (re-locate the spans in the output with step 3–5). Any failure raises `RewriteError` and leaves no file.
10. Write to a temp file in the output folder, `os.replace` into place. Refuse when `output_path` resolves (realpath, case-insensitively) to `xml_path`.

- [ ] **Step 1: Failing tests** (`tests/test_xml_rewrite.py`; build inputs as explicit byte strings):
  - `test_only_the_changed_values_differ`: UTF-8 document with a comment, `&amp;` in a name, odd indentation and a trailing newline; change `Quantity` `25→300`, `Unit` `box→szt`, `UnitPrice` `8.50→0.708333` on item 0; assert output equals the input with exactly those three substrings replaced (`data.replace(b"<Quantity>25<", b"<Quantity>300<")…`).
  - `test_legacy_encoding_is_preserved`: same in `iso-8859-2` with `ż` in a name and a new unit `"sztuką"`; output decodes as iso-8859-2 and the name bytes are unchanged.
  - `test_utf16_document`: UTF-16 with BOM round-trips with one change.
  - `test_namespaced_document_keeps_its_prefixes`: default namespace plus a prefixed element; `b"ns0:"` not in output; bytes outside the change identical.
  - `test_second_item_with_the_same_tags`: two items both `box`; changing item 1 leaves item 0's bytes untouched.
  - `test_a_same_named_element_earlier_in_the_document_is_not_rewritten`: a decoy `<Quantity>25</Quantity>` in the header.
  - `test_whitespace_inside_the_element_is_kept`: `<Unit>\n  box\n</Unit>` → `<Unit>\n  szt\n</Unit>`.
  - `test_cdata_value_stays_cdata`: `<Unit><![CDATA[box]]></Unit>` → `<Unit><![CDATA[szt]]></Unit>`.
  - `test_new_value_is_escaped`: new unit `"a&b"` is written as `a&amp;b`.
  - `test_empty_element_can_be_filled`: `<Unit></Unit>` with `old=""`.
  - `test_self_closing_and_nested_values_are_unwritable`: `unwritable_reason` non-empty for `<Quantity/>` and `<Quantity><v>1</v></Quantity>` and a missing tag; `""` for a plain one.
  - `test_a_stale_value_aborts`: `Change(old="24")` against `25` raises `RewriteError`, and `write_converted` leaves no output file.
  - `test_unencodable_unit_aborts`: unit `"m²"` in an `iso-8859-2` document raises `RewriteError`.
  - `test_doctype_is_refused`.
  - `test_the_source_is_never_the_target`: `write_converted(p, p, …)` raises; source bytes unchanged.
  - `test_source_bytes_are_untouched_after_a_save`.
  - `test_suggested_name_avoids_existing_files`: `invoice_converted.xml` exists → `invoice_converted_2.xml`.
  - in `tests/test_naming.py`: `allocate("a", ".xml") == "a.xml"`; default still `.pdf`.
- [ ] **Step 2:** Run — fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `python3 -m pytest tests/test_xml_rewrite.py tests/test_naming.py tests/test_batch.py -q` — pass.

### Task 5: Invoice analysis and saving (GUI-free)

**Files:** Modify `units.py`; Test `tests/test_units_invoice.py`

**Interfaces — Consumes:** Tasks 1–4. **Produces:**

```python
@dataclass
class UnitLine:
    index: int; code: str; name: str
    quantity_text: str; unit: str; unit_price_text: str; net_text: str
    quantity_value: Decimal | None        # as read, for the "2,000 → 2" display
    problem: str                          # "" when convertible
    remembered: tuple[Decimal, str] | None
    can_remember: bool
@dataclass
class InvoiceUnits:
    invoice_number: str; supplier_key: str
    lines: list[UnitLine]                 # only lines whose unit is not a base unit
    base_line_count: int
def analyse_invoice(xml_path: str, config: MappingConfig, base_units: list[str], store: FactorStore) -> InvoiceUnits
def preview(line: UnitLine, factor: Decimal, base_unit: str, decimal_separator: str) -> Conversion
def net_drift(line: UnitLine, conversion: Conversion, decimal_separator: str) -> Decimal | None   # None if not computable
def save_converted(xml_path: str, output_path: str, config: MappingConfig, analysis: InvoiceUnits,
                   choices: dict[int, tuple[Decimal, str]], store: FactorStore | None) -> int   # lines converted
```

- `supplier_key` is the `supplier_nip` value, else `supplier_name`, else `""`.
- `problem` is set (and the line excluded from saving) when: `config.decimal_separator` is not set; the quantity is unreadable; the unit price is present, non-blank and unreadable; or `unwritable_reason` is non-empty for quantity, unit, or a non-blank unit price. A missing or blank unit price is not a problem — it is skipped.
- `remembered` is used only when its base unit is still a base unit (Review Focus 2).
- `save_converted` builds `Change`s for the chosen lines only, calls `write_converted`, then — when `store` is given — stores each chosen factor for lines with `can_remember` and saves the store. Choices for a line with a `problem` raise `ValueError`. With no choices it raises `ValueError` and writes nothing.
- `net_drift` is `|quantity × price − net|` using exact converted decimals read back from the formatted strings.

- [ ] **Step 1: Failing tests** (use `make_invoice` and `british_config`, setting `decimal_separator="."` via `dataclasses.replace`):
  - example-shaped invoice (`item_overrides={"Unit": "box"}` for 3 items) → 3 lines, `base_line_count == 0`; with `Unit` `"KG"` → 0 lines, `base_line_count == 3`.
  - end to end: `save_converted` with `{0: (Decimal("12"), "szt")}` writes a file whose item 0 reads `300` / `szt` / `0.125` (fixture price `1.50`), items 1–2 unchanged, header values unchanged, and the source file bytes unchanged.
  - two lines, same unit, factors 12 and 24 → each converts with its own.
  - remembering: after a save with a store, a fresh `analyse_invoice` reports `remembered == (Decimal("12"), "szt")` for that product; another supplier VAT number → `None`; removing `szt` from the base units → `None`.
  - same product code on two lines with factors 12 then 24 → store holds 24.
  - `header_overrides={"SupplierVatNumber": ""}` → key falls back to the supplier name; both blank → `can_remember is False`.
  - separator not set → every line has a non-empty `problem`; `save_converted` with a choice raises.
  - `item_overrides={"Quantity": "abc"}` → `problem` mentions the quantity.
  - decimal-comma invoice (`Quantity` `"2,000"`, `UnitPrice` `"4,50"`, separator `","`) with factor 12 → `24,000` and `0,375`.
  - an invoice with zero items → no lines, no error.
  - `net_drift` is `Decimal("0")`-ish (`< Decimal("0.005")`) for the 12-per-box case and `> 0.005` for a quantity/price pair chosen to drift (`Quantity 3`, `UnitPrice 0.10`, `NetAmount 0.30`, factor 7 → 21 × 0.014286 = 0.300006 → below; use `NetAmount 0.35` to assert above).
  - the converted `example_invoice.xml` (copied to `tmp_path`, both `box` lines and the `pkt` line converted) renders with `xml_to_pdf` (uses `fonts_dir`).
- [ ] **Step 2:** Run — fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run `python3 -m pytest tests/test_units_invoice.py -q` — pass.

### Task 6: Units tab and base-unit editor

**Files:** Create `gui_units.py`; Modify `gui.py`; Test `tests/test_gui_units.py`

**Interfaces — Produces** (names the tests drive):

```python
# gui.py — App
self.decimal_separator_var: ctk.StringVar        # "", "," or "."; read by _build_config, set by _on_config_selected
self.settings: units.Settings; self.factor_store: units.FactorStore
self.tab_units; self.units_tab: gui_units.UnitsTab
def _set_base_units(self, units: list[str]) -> None     # cleans, saves settings, refreshes the tab
# gui_units.py
class UnitsTab:
    def __init__(self, parent, app)
    def refresh(self) -> None                    # re-analyse app.xml_path with app._build_config()
    rows: list[UnitRow]                          # one per non-base line
    summary_label; save_button; remember_var; separator_menu
    def apply_to_all(self, row_index: int) -> None
    def save_to(self, output_path: str) -> bool  # no dialogs; returns False and sets status on failure
    def missing_rows(self) -> list[UnitRow]      # non-base rows without a usable factor
class UnitRow: line: UnitLine; factor_var; base_var; result_label; note_label
```

Behaviour: the tab is added after "Batch" as **"Units"**. `refresh()` runs after `_load_xml`, after `_on_config_selected`, when a mapping dropdown or the separator changes, and after `_set_base_units`. While the separator is not set, a selector line reads `Decimal separator in this supplier's files:` with values `,` and `.`, rows are disabled, and a note says the choice is stored with **Save Config**. Each row shows code, description, `quantity_text → value as read`, unit, a factor entry, a base-unit menu, the live result (`300 szt x 0.708333`), and a note: `remembered`, the `problem`, `not remembered: no product code`, or `net differs by 0.01`. **Apply to all "<unit>"** fills only rows that have the same source unit (case-insensitive), no problem and an empty factor. The Save button handler asks for the path (`filedialog.asksaveasfilename`, default from `suggest_output_path`), confirms via `messagebox.askyesno` listing `missing_rows()` when any, then calls `save_to`. `save_to` itself raises no dialogs so tests can call it. With no rows the summary reads `Nothing to convert: all N lines are already in base units.` and Save is disabled. The Options tab gains a "Base units" entry (comma-separated) with a **Save** button calling `_set_base_units`; an invalid list shows the error in the status bar and keeps the old list. A settings or factor file with `.error` is reported once in the status bar at start-up.

Follow the existing threading rule only if work is moved off the main thread; analysing and saving one invoice is fast enough to run inline.

- [ ] **Step 1: Failing tests** (`tests/test_gui_units.py`, `pytestmark = pytest.mark.gui`, `from test_gui_config import _run_in_gui`; point the app at temp settings/factor files by setting `units` module paths or `HOME`-independent env before `App()` — add an `XML2PDF_APP_DIR` override **only if** no cleaner seam exists; prefer monkeypatching `paths.app_dir` inside the snippet before importing `gui`):
  - opening `example_invoice.xml` and selecting `.` lists 3 rows with units `box, box, pkt`.
  - before a separator is chosen, `save_button` is disabled and each row's factor entry is disabled.
  - typing `12` into row 0 shows a result containing `300 szt`.
  - `apply_to_all(0)` fills row 1 (`box`) and leaves row 2 (`pkt`) empty; a row already filled with `24` keeps `24`.
  - `save_to(path)` with rows 0–1 filled writes a file where item 0 has `<Quantity>300</Quantity>`, item 2 still has `pkt`, and returns `True`; `missing_rows()` has one row.
  - after that save, re-opening the same XML pre-fills rows 0–1 and marks them `remembered`.
  - `_set_base_units(["box", "szt"])` leaves only the `pkt` row.
  - `_build_config().decimal_separator == "."` after selecting it, and selecting a profile resets it to that profile's value.
  - a `make_invoice` file whose units are all `kg` shows the "Nothing to convert" summary and a disabled Save.
- [ ] **Step 2:** Run with the customtkinter interpreter — fail.
- [ ] **Step 3:** Implement `gui_units.py`, wire it into `gui.py` (`__init__`, `_build_tabs`, `_build_options_tab`, `_load_xml`, `_build_config`, `_on_config_selected`).
- [ ] **Step 4:** Run `tests/test_gui_units.py tests/test_gui_config.py tests/test_gui_batch.py` — pass, **0 skipped**.

### Task 7: Documentation and version

**Files:** Modify `__about__.py`, `CHANGELOG.md`, `README.md`, `CLAUDE.md`

- [ ] **Step 1:** `__version__ = "0.8.0"`. Fix any test pinned to the version string.
- [ ] **Step 2:** `CHANGELOG.md`: move to a new `[0.8.0] — 2026-11-30` section under `[Unreleased]` (Added: Units tab, base units setting, remembered factors, `decimal_separator` on profiles, `xml_rewrite.py`/`units.py`/`gui_units.py`); add the compare/tag links. Released sections above stay untouched.
- [ ] **Step 3:** `README.md`: a "Converting units" section (what it does, the worked example, where the two files live, that the original is never overwritten, that it is GUI-only for now); add the new modules to "Project Structure".
- [ ] **Step 4:** `CLAUDE.md`: add `units.py`, `xml_rewrite.py`, `gui_units.py` to the module table; add an invariant: *Conversion never guesses a number format — `units.parse_decimal` with the profile's separator, not `parse_amount`.*
- [ ] **Step 5:** Full suite with both interpreters: `python3 -m pytest tests/ -q` and the customtkinter one with `-rs`; confirm no GUI test skipped in the latter. Run the suite once against reportlab 5.x only if a rendering file changed (none planned).

Tagging, pushing and the GitHub release are not part of this plan; the maintainer confirms them separately.
