# Unit conversion: rewrite an invoice XML into base units — design

Date: 2026-11-30 · Status: draft for approval · Target: v0.8.0 (minor: new feature)

Markers used below: **[M]** decided by the maintainer in conversation;
**[C]** a call made while writing this up, open to correction.

## Why

The maintainer's own program imports supplier invoice XMLs and already reads
the suppliers' formats without trouble. What it cannot do is cope with units:
when a line is sold in `box` or `pkt` rather than in a unit the program works
in, someone recalculates quantity and unit price by hand for every such line,
on every invoice. Its parser is inflexible, so the fix has to happen before the
import, in the XML itself.

Success: open a supplier invoice, see every line whose unit is not a base unit,
type `box = 12 szt` once per product, check the result on screen, and save a new
XML that the maintainer's program imports with nothing left to recalculate. The
next invoice with the same product arrives with the factor already filled in.

## Goals

1. **Base units are application settings** [M]: a user-editable list, default
   `l`, `m`, `kg`, `szt`, saved and restored between runs.
2. **Detect lines whose unit is not a base unit** and open the invoice for
   editing with a conversion window [M].
3. **Convert a line** from `<unit> = <factor> <base unit>`: quantity multiplied,
   unit replaced, unit price divided [C, shown to the maintainer as a worked
   example and not objected to].
4. **Six decimal places** for calculated values; rounding to money happens only
   in the invoice totals, which this feature does not touch [M].
5. **Remember the factor per product code** and reuse it on later invoices [M].
6. **Apply a factor to one line or across the invoice** [M].
7. **Always show the invoice before saving** [M]. Nothing is written without the
   user seeing the converted lines and pressing Save.
8. **The output is the supplier's own file with only the converted values
   changed** [M: approach 1]. Every other byte is identical to the input.
9. **The number format is defined in the supplier's profile** [M: "',' czy '.'
   czy inny format definiowany do szablonu dostawcy"]. Numbers are never
   guessed when converting.

## Non-goals

- **Batch / folder conversion.** Explicitly deferred to a later stage by the
  maintainer: "batch w kolejnym etapie. zaczynamy ostrożnie". Do not add a CLI
  flag, a queue, or silent conversion of known products in this stage.
- **A different output schema.** The maintainer's program reads the supplier's
  layout; no tag is renamed, added, removed or reordered.
- **Unit-wide rules** such as `g = 0.001 kg` for every product. Factors are per
  product [M: "zależy od produktu"]. The "apply to all" button covers the
  repetitive case within one invoice.
- **Other per-unit fields** (gross unit price, per-unit discount, per-unit
  weight). The maintainer confirmed the importer needs only quantity, unit and
  net unit price converted [M]. No new mapping slots.
- **Changing how the PDF reads numbers.** `pdf_renderer.parse_amount` keeps its
  tolerant guessing for rendering; the conversion does not use it (see below).
- **Recalculating money.** Line net amounts, VAT and invoice totals are the
  supplier's figures and are never rewritten [C].
- **Converted values in the PDF.** The PDF renderer is unchanged; it renders
  whatever XML it is given, including a converted one.

## Anti-goals

- **A silently wrong quantity.** A factor must never reach a line the user has
  not seen. This is why "apply to all" fills fields for review instead of
  converting, and why remembered factors are shown, not hidden.
- **An output the maintainer's program rejects** because of something nobody
  meant to change (declaration, namespace prefixes, comments, whitespace).
- **Overwriting the supplier's original file.**

## Constraints

- Flat modules at the repo root, importing each other as top-level modules; no
  new runtime dependency (`lxml` was considered and rejected, see Approaches).
- Everything the user sees is English: tab name, labels, messages. Base unit
  names are data the user types (`szt`), not labels.
- `configs/*.json` and `example_invoice.xml` are protected and stay untouched.
  Unit settings and remembered factors must **not** live in `configs/`:
  `mapping.available_configs()` lists every `*.json` there as a mapping profile.
- Documents with a DOCTYPE are refused, as `xml_parser.parse_invoice_tree`
  already does; the rewriter must apply the same check before parsing.
- Existing invariants apply, in particular: a path/position must resolve to the
  element that was read (2), amounts are parsed tolerantly (5), never mutate a
  caller's `MappingConfig` (8).
- Tests assert on the real artifact (the written XML bytes), written first.

## Approaches

How to write the changed XML so the rest stays as the supplier sent it.

1. **Replace only the changed values inside the original bytes — chosen [M].**
   Find the exact byte span of each quantity, unit and unit-price value and
   substitute only those spans. Everything else is byte-identical. More code,
   and positions must be matched to invoice lines carefully, but it is the only
   option that cannot break the import through an unrelated change, and a test
   can state "exactly these fields differ".
2. **Parse, modify, re-serialise with `xml.etree`.** Least code, but
   serialisation rebuilds the file: comments are lost, namespace prefixes become
   `ns0:`, the declaration and attribute quoting change. The app's current
   parser also strips namespaces on read, so the tree it holds cannot be written
   back as is. Rejected: valid XML that the inflexible importer may refuse, found
   out only at import time.
3. **The same with `lxml`.** Preserves more (comments, prefixes) but still not
   byte-identical outside the changed fields, and adds a compiled dependency to
   bundle on three platforms. Rejected.

Feasibility of 1 was checked with a throwaway script: `xml.parsers.expat`'s
`CurrentByteIndex`, read in the start- and end-element handlers, gives offsets
into the original bytes that slice out `<Q>25` correctly for UTF-8, ISO-8859-2
and UTF-16 input, with entities and a default namespace present.

## Behaviour

### Settings and remembered factors

- Two JSON files beside the executable (`paths.app_dir()`; the project
  directory when run from source), not inside `configs/` [C]:
  - `settings.json` — `{"base_units": ["l", "m", "kg", "szt"]}`. Kept as a
    general settings file so later settings have a home.
  - `unit_factors.json` — the remembered factors.
  Both are added to `.gitignore`. A missing file means defaults / no factors; a
  corrupt file is reported and treated as empty, never silently overwritten
  until the user next saves.
- Base units are edited in the existing **Options** tab [C]: an editable list
  (add, remove, reorder), saved immediately. At least one base unit must remain.
- A unit is a base unit if it equals one, compared case-insensitively after
  trimming whitespace [C]. A line already in a base unit is never changed, even
  if its spelling differs in case (`KG` stays `KG`).
- **Factor key** [C]: supplier VAT number + product code + source unit, each
  trimmed and case-folded. The maintainer asked for "kod produktu"; supplier and
  source unit were added because the same code can mean different goods at two
  suppliers, and the same product can be invoiced in `box` one month and `pkt`
  the next. Stored value: factor (as a decimal string) and target base unit.
  - No product code on a line: it can be converted but not remembered; the
    window says so on that row.
  - No supplier VAT number: fall back to the supplier name as the key part; if
    that is empty too, convert without remembering and say so.
- The fields are read through the active mapping (`item_qty`, `item_unit`,
  `item_unit_price`, `item_code`, `item_name`, `supplier_nip`,
  `supplier_name`), so the feature works for every profile.

### The conversion

For a line with quantity `q`, unit price `p`, and `unit = f base`:

```
before:  25 box  x 8.50      = 212.50
box = 12 szt
after:   300 szt x 0.708333  = 212.50   (net amount untouched)
```

- New quantity `q * f`; new unit `base`; new unit price `p / f`.
- Arithmetic in `decimal.Decimal`, never `float` [C].
- **Reading numbers** [M: format comes from the profile; C: the details].
  `parse_amount` must not be used here: it reads a lone comma followed by three
  digits as a thousands separator, so `2,000 box` at `box = 12 szt` would be
  written as 24000 instead of 24, silently.
  - `MappingConfig` gains `decimal_separator: str = ""`, saved and loaded with
    the profile exactly as `filename_pattern` is. Allowed values: `","`, `"."`
    and `""` (not set). The bundled `configs/*.json` are not edited, so they
    load as "not set".
  - With the separator known, parsing is strict: the last occurrence of that
    character is the decimal point; spaces, non-breaking spaces, apostrophes
    and the *other* of `,`/`.` are grouping and are dropped; a leading minus is
    kept; anything else left over (letters, a second decimal separator) makes
    the value unreadable. This covers `1 234,56`, `1.234,56`, `1,234.56` and
    `1'234.56` with a single setting.
  - While it is not set, the Units tab converts nothing: it shows a selector
    ("Decimal separator in this supplier's files: `,` / `.`") and the rows stay
    read-only until one is chosen. The choice is part of the config the app
    builds and is stored by the existing **Save Config**; the tab says so.
  - The window shows the number as read next to the supplier's text
    (`2,000 → 2`), so a wrong setting is visible before saving.
- Both results are quantised to 6 decimal places, `ROUND_HALF_UP` [M: 6 places;
  C: rounding mode].
- **Written format** [C]: trailing zeros are trimmed, but never below the
  number of decimals the original value had (`8.50` → `0.708333`; `25` → `300`;
  `2,50` × 4 → `10,00`). The profile's decimal separator is written. No
  thousands separators are written.
- The factor must be a positive number; the field accepts a decimal comma.
- A line whose quantity or unit price cannot be read as a number cannot be
  converted; its row shows why and it is left unchanged. A line with no
  unit-price element at all converts quantity and unit only.
- The window shows, per converted row, the supplier's net amount next to
  `new quantity × new price` and flags a difference of more than 0.005 so the
  user sees rounding drift. It is information only; nothing is corrected.

### The window

A new **Units** tab in the main window [C], working on the XML already loaded
in the app with the active mapping:

```
Invoice INV-2026-0142 · 3 lines need converting

 Code     Description      Qty   Unit   Factor            Result
 PC-0001  UHT milk 1l      25    box  = [ 12 ] [szt v]    300 szt x 0.708333   remembered
 PC-0002  Wheat flour      40    box  = [    ] [kg  v]    —
 PC-0007  Stretch film     60    pkt  = [    ] [m   v]    —

 [Apply to all "box"]                          [Save XML...]
 [x] Remember factors for these products
```

- Lists only lines whose unit is not a base unit. Lines already in base units
  are summarised in one line of text ("12 lines already in base units").
- A remembered factor is pre-filled and marked `remembered`; it stays editable.
  Nothing is converted until Save.
- **Apply to all "<unit>"** copies the selected row's factor and base unit into
  every *empty* row with the same source unit. It never overwrites a filled or
  remembered row, and it only fills fields — the user still reviews them [C].
- The Result column updates as the user types.
- **Save XML…** opens a save dialog. Default folder: the source file's; default
  name `<source stem>_converted.xml`, made collision-free with
  `naming.NameAllocator` [C]. Choosing the source file itself is refused.
- If some non-base rows have no factor, Save asks for confirmation and lists
  them; confirmed, they are written unchanged [C].
- With "Remember factors" ticked (default on), factors are stored on a
  successful save, replacing any earlier factor for the same key.
- If no line needs converting, the tab says so and Save is disabled: the
  original already imports as it is.
- The tab refreshes when another XML is loaded, the mapping changes, or the
  base units change.

### Writing the file

- Work on the original bytes. Locate each target value by parsing those bytes
  with `xml.parsers.expat` and recording byte offsets, then substitute spans
  from the end of the file backwards so earlier offsets stay valid.
- A span must belong to the same line item the reader saw (invariant 2): match
  by the item's position among the elements selected by the mapping's
  `item_xpath`, and verify before writing that the old text in each span equals
  the value that was displayed. Any mismatch aborts the save with an error.
- New text is XML-escaped and encoded in the document's own encoding. A base
  unit name that cannot be encoded in it aborts the save with a clear message.
- Only the text content is replaced; tags, attributes and surrounding
  whitespace stay. Leading/trailing whitespace inside the element is preserved.
  A CDATA value is replaced by CDATA.
- **Self-check before the file is kept** [C]: re-read the output with
  `InvoiceData` and confirm that (a) every converted field holds the new value,
  (b) every other header and item value is unchanged, and (c) the bytes outside
  the replaced spans are identical to the input. Write to a temporary file in
  the target folder and rename it into place only when the check passes.

## Structure

Left to the builder, with this suggested split [C]:

| Module | Owns |
|---|---|
| `units.py` | Settings and factor store (load/save), base-unit test, the conversion arithmetic and number formatting. No GUI imports. |
| `xml_rewrite.py` | Locating value spans in the original bytes, substitution, the self-check. No GUI imports. |
| `gui.py` (or a `gui_units.py` it imports) | The Units tab and the base-unit editor in Options. |

`gui.py` is already ~1000 lines; a separate module for the tab is welcome if it
keeps the tab testable, but is not required.

## Testing

Failing tests first, asserting on written bytes:

- Byte-identity outside the changed spans, for UTF-8, a legacy 8-bit encoding
  (ISO-8859-2 or windows-1250) and a namespaced document, with comments and
  entities present.
- The worked example above, a decimal-comma invoice, a factor below 1, and a
  value needing all six decimals.
- `2,000` with the separator set to `,` converts as 2 (the regression the
  tolerant parser would cause), and as 2000 with it set to `.`; grouped values
  (`1 234,56`, `1.234,56`, `1,234.56`) read correctly; an unreadable value
  blocks its row; nothing converts while the separator is not set.
- `decimal_separator` round-trips through a saved profile; a profile without
  the key loads as not set; the bundled profiles are unchanged on disk.
- Two lines with the same unit and different factors convert independently.
- A same-named element earlier in the document is not the one rewritten.
- Remembered factors: saved, reloaded, pre-filled; different supplier or source
  unit does not match; missing product code is not remembered.
- Settings round-trip; corrupt settings file; neither file appears as a mapping
  profile.
- The original file is never modified; an existing output name is not
  overwritten.
- The converted `example_invoice.xml` still renders to a PDF.
- GUI (marker `gui`): the tab lists the non-base lines of the example invoice,
  "Apply to all" fills only empty same-unit rows, Save writes the file.

## Release

v0.8.0 per the project's release rules: version in `__about__.py`, a
`CHANGELOG.md` entry, a README section, and the module table in `CLAUDE.md`.
Tagging and publishing are separate steps the maintainer confirms.

## Left to the builder

- The exact widgets and layout of the tab and the base-unit editor.
- Wording of messages (English).
- Internal data shapes and JSON layout of the two files.
- How empty elements (`<Unit/>`, `<Unit></Unit>`) are handled, provided the
  byte-identity rule holds for everything outside the element.

## As built — differences from this design

Recorded after implementation and review, 2026-11-30.

- **Base-unit editor** is a comma-separated field with a Save button on the
  Options tab, not an add/remove/reorder list.
- **"Apply to all"** is a per-row `All "<unit>"` button, shown only when
  another line shares the unit; there is no row selection.
- **Net amount** is not printed beside every result; only the note
  `net differs by …` appears when it no longer rounds to the supplier's figure.
- **The tab refreshes when it is selected**, not on every mapping-dropdown
  change. Loading an XML, selecting a profile, and changing the separator or
  base units refresh it at once.
- **Stricter than designed, after review:**
  - the unit-price slot must be mapped, or no line converts (an unmapped slot
    would leave the old per-box price beside the new quantity);
  - grouping must come in threes and digits must be ASCII, so a number written
    for the other separator is unreadable rather than misread;
  - the price is shown as read as well as the quantity;
  - before writing, the product code and name of each converted line are
    compared with what was shown, not only the three values;
  - a factor file that cannot be written no longer reports the save as failed;
  - output and state files are created with ordinary permissions, not 0600.
