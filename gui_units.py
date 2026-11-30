"""
gui_units.py
============
The Units tab: lines of the loaded invoice that are not in a base unit, a
factor for each, and saving the converted copy. All arithmetic and file work
lives in units.py and xml_rewrite.py; this module only shows and collects.
"""

from __future__ import annotations

import os
from decimal import Decimal
from tkinter import filedialog, messagebox

import customtkinter as ctk

from units import (
    Conversion, InvoiceUnits, UnitLine, analyse_invoice, count_decimals, format_decimal,
    net_drift,
    parse_decimal, parse_factor, preview, save_converted,
)
from xml_rewrite import suggest_output_path

NOT_SET = "not set"
NO_RESULT = "—"
# Above half a penny the converted line no longer rounds to the supplier's
# net amount, which is worth a note; below it, it does.
DRIFT_LIMIT = Decimal("0.005")
MUTED = ("gray40", "gray65")
WARNING = "#CC7722"
DESCRIPTION_COLUMN = 1
# Narrower than this and a name becomes a column of single words.
MIN_DESCRIPTION_WIDTH = 120
CELL_PADX = 4


class UnitRow:
    """The widgets and state of one line waiting for a factor."""

    def __init__(self, tab: "UnitsTab", parent, grid_row: int, line: UnitLine):
        self.tab = tab
        self.line = line
        self.factor_var = ctk.StringVar(value="")
        self.base_var = ctk.StringVar(value=tab.base_units[0])
        self._prefilled: tuple[str, str] | None = None

        if line.remembered is not None:
            factor, base = line.remembered
            self._prefilled = (format(factor.normalize(), "f"), base)
            self.factor_var.set(self._prefilled[0])
            self.base_var.set(base)

        # What the row started with, so a refresh can tell an edit — including
        # clearing a remembered factor — from an untouched row.
        self.initial = (self.factor_var.get(), self.base_var.get())

        usable = not line.problem
        state = "normal" if usable else "disabled"
        cell = dict(padx=4, pady=2, sticky="w")

        ctk.CTkLabel(parent, text=line.code or "—").grid(row=grid_row, column=0, **cell)
        # In full, wrapped: a name cut at 20 characters did not say which of
        # two similar products the row was. UnitsTab sets the wrap width.
        self.description_label = ctk.CTkLabel(
            parent, text=line.name, anchor="w", justify="left",
            wraplength=tab.description_wrap)
        self.description_label.grid(row=grid_row, column=DESCRIPTION_COLUMN,
                                    padx=CELL_PADX, pady=2, sticky="ew")
        self.quantity_label = ctk.CTkLabel(parent, text=self._as_read(line.quantity_text))
        self.quantity_label.grid(row=grid_row, column=2, **cell)
        self.price_label = ctk.CTkLabel(parent, text=self._as_read(line.unit_price_text))
        self.price_label.grid(row=grid_row, column=3, **cell)
        ctk.CTkLabel(parent, text=f"{line.unit or '(none)'}  =").grid(
            row=grid_row, column=4, **cell)
        self.factor_entry = ctk.CTkEntry(parent, textvariable=self.factor_var,
                                         width=60, state=state)
        self.factor_entry.grid(row=grid_row, column=5, **cell)
        self.base_menu = ctk.CTkOptionMenu(parent, variable=self.base_var, width=70,
                                           values=tab.base_units, state=state)
        self.base_menu.grid(row=grid_row, column=6, **cell)
        self.apply_button = ctk.CTkButton(
            parent, text=f'All "{line.unit}"', width=80, state=state,
            fg_color="transparent", border_width=1, text_color=("gray10", "gray90"),
            command=lambda: tab.apply_to_all(tab.rows.index(self)))
        self.apply_button.grid(row=grid_row, column=7, **cell)
        # The note sits under the result, not beside it: a ninth column ran
        # off the right edge of the window, where nobody would read
        # "remembered" or "net differs by 0.01".
        outcome = ctk.CTkFrame(parent, fg_color="transparent")
        outcome.grid(row=grid_row, column=8, **cell)
        self.result_label = ctk.CTkLabel(outcome, text=NO_RESULT, anchor="w", height=18)
        self.result_label.grid(row=0, column=0, sticky="w")
        self.note_label = ctk.CTkLabel(outcome, text="", text_color=MUTED, anchor="w",
                                       justify="left", height=14, wraplength=230,
                                       font=ctk.CTkFont(size=11))
        self.note_label.grid(row=1, column=0, sticky="w")

        self.widgets = [w for w in parent.grid_slaves(row=grid_row)]
        self.factor_var.trace_add("write", lambda *_a: self.update())
        # The menu's command only fires on a click; "Apply to all" and a
        # remembered factor set the variable directly.
        self.base_var.trace_add("write", lambda *_a: self.update())
        self.update()

    def _as_read(self, text: str) -> str:
        """The supplier's text, plus the number it was read as when they differ.

        Showing the reading is the user's one chance to notice a wrong decimal
        separator before 2,000 boxes become two thousand. Both quantity and
        price get it: an invoice with whole quantities shows the mistake only
        in its prices.
        """
        if not text:
            return "—"
        sep = self.tab.config.decimal_separator
        try:
            value = parse_decimal(text, sep)
            decimals = count_decimals(text, sep)
        except ValueError:
            return text
        # Only where a reader could take it either way: grouping was dropped,
        # or three digits follow the separator. "8.50 → 8.5" on every row
        # would bury the one arrow that matters.
        grouped = format_decimal(value, sep, decimals) != text
        read = format_decimal(value, sep)
        return f"{text} → {read}" if (grouped or decimals == 3) and read != text else text

    def _conversion(self) -> tuple[Decimal, str, Conversion] | None:
        """Factor, base unit and the converted line, or None if unusable."""
        if self.line.problem:
            return None
        try:
            factor, base = parse_factor(self.factor_var.get()), self.base_var.get()
            return factor, base, preview(self.line, factor, base,
                                         self.tab.config.decimal_separator)
        except ValueError:
            return None

    def choice(self) -> tuple[Decimal, str] | None:
        """(factor, base unit) when this row can be converted, else None."""
        found = self._conversion()
        return (found[0], found[1]) if found else None

    def update(self) -> None:
        """Recompute the result and the note from what is typed."""
        line = self.line
        if line.problem:
            self.result_label.configure(text=NO_RESULT)
            self._show_note(line.problem, WARNING)
            return

        typed = self.factor_var.get().strip()
        found = self._conversion()
        note, colour = "", MUTED
        if not typed:
            result = NO_RESULT
        elif found is None:
            try:
                parse_factor(typed)
                result = "cannot be converted: out of range"
            except ValueError:
                result = "not a positive number"
        else:
            sep = self.tab.config.decimal_separator
            converted = found[2]
            result = f"{converted.quantity} {converted.unit}"
            if converted.unit_price is None:
                note = "no unit price on this line; only the quantity changes"
            else:
                result += f" x {converted.unit_price}"
                drift = net_drift(line, converted, sep)
                if (converted.unit_price_value == 0
                        and parse_decimal(line.unit_price_text, sep) != 0):
                    note, colour = "unit price rounds to zero at six decimals", WARNING
                elif drift is not None and drift > DRIFT_LIMIT:
                    note, colour = f"net differs by {format_decimal(drift, sep, 2)}", WARNING

        if not note:
            if self._prefilled == (typed, self.base_var.get()):
                note = "remembered"
            elif not line.can_remember:
                missing = "product code" if not line.code.strip() else "supplier"
                note = f"will not be remembered: no {missing}"
        self.result_label.configure(text=result)
        self._show_note(note, colour)

    def _show_note(self, text: str, colour) -> None:
        self.note_label.configure(text=text, text_color=colour)
        if text:
            self.note_label.grid()
        else:
            self.note_label.grid_remove()  # an empty label would still take a line

    def destroy(self) -> None:
        for widget in self.widgets:
            widget.destroy()


class UnitsTab:
    HEADINGS = ("Code", "Description", "Qty", "Price", "Unit", "Factor", "Into", "", "Result")

    def __init__(self, parent, app):
        self.app = app
        self.rows: list[UnitRow] = []
        self.analysis: InvoiceUnits | None = None
        self.config = app._build_config()
        self.base_units = list(app.settings.base_units)
        self._xml_path: str | None = None

        frame = ctk.CTkFrame(parent, fg_color="transparent")
        frame.pack(fill="both", expand=True, padx=12, pady=10)

        self.summary_label = ctk.CTkLabel(frame, text="", anchor="w", justify="left")
        self.summary_label.pack(fill="x")

        sep_frame = ctk.CTkFrame(frame, fg_color="transparent")
        sep_frame.pack(fill="x", pady=(6, 2))
        ctk.CTkLabel(sep_frame, text="Decimal separator in this supplier's files:").pack(side="left")
        self.separator_menu = ctk.CTkOptionMenu(sep_frame, width=90,
                                                values=[NOT_SET, ",", "."],
                                                command=self.set_separator)
        self.separator_menu.pack(side="left", padx=6)
        ctk.CTkLabel(sep_frame, text="Stored in the profile by Save Config.",
                     text_color=MUTED).pack(side="left")

        self.table = ctk.CTkScrollableFrame(frame)
        self.table.pack(fill="both", expand=True, pady=6)
        # The description takes whatever the other columns leave, and wraps
        # to it. Fixed widths cut the right-hand columns off in a narrow
        # window and left the table in a corner of a wide one.
        self.description_wrap = MIN_DESCRIPTION_WIDTH
        self.table.grid_columnconfigure(DESCRIPTION_COLUMN, weight=1)
        self.table.bind("<Configure>", lambda _e: self._fit_description(), add="+")
        for column, heading in enumerate(self.HEADINGS):
            ctk.CTkLabel(self.table, text=heading, font=ctk.CTkFont(weight="bold")).grid(
                row=0, column=column, padx=4, pady=(0, 4), sticky="w")

        bottom = ctk.CTkFrame(frame, fg_color="transparent")
        bottom.pack(fill="x")
        self.remember_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(bottom, text="Remember factors for these products",
                        variable=self.remember_var).pack(side="left")
        self.save_button = ctk.CTkButton(bottom, text="Save XML...", width=120,
                                         fg_color="#2E86DE", state="disabled",
                                         command=self._on_save_clicked)
        self.save_button.pack(side="right")

        self.refresh()

    # ── State ───────────────────────────────────────────

    def set_separator(self, value: str) -> None:
        """Choose how this supplier writes numbers; part of the config from now on."""
        self.app.decimal_separator_var.set(value if value in (",", ".") else "")
        self.refresh()

    @staticmethod
    def _identity(line: UnitLine) -> tuple:
        return (line.index, line.code, line.unit, line.quantity_text)

    def refresh(self, keep_typed: bool = True) -> None:
        """Re-read the loaded invoice with the app's current mapping and settings.

        Edits not yet saved survive a refresh of the same file (switching
        tabs, changing the base units). Only rows the user changed are carried
        — a cleared remembered factor stays cleared — and only onto the same
        product at the same position, never onto whatever now sits there.
        """
        app = self.app
        typed = {}
        if keep_typed and self._xml_path == app.xml_path:
            typed = {self._identity(r.line): (r.factor_var.get(), r.base_var.get())
                     for r in self.rows
                     if (r.factor_var.get(), r.base_var.get()) != r.initial}
        for row in self.rows:
            row.destroy()
        self.rows = []
        self.analysis = None
        self._xml_path = app.xml_path

        self.config = app._build_config()
        self.base_units = list(app.settings.base_units)
        self.separator_menu.set(self.config.decimal_separator or NOT_SET)
        self.save_button.configure(state="disabled")

        if not app.xml_path:
            self.summary_label.configure(text="Open an invoice XML to check its units.")
            return
        try:
            analysis = analyse_invoice(app.xml_path, self.config, self.base_units,
                                       app.factor_store)
        except Exception as exc:
            self.summary_label.configure(text=f"The invoice could not be read: {exc}")
            return
        self.analysis = analysis

        for number, line in enumerate(analysis.lines, 1):
            row = UnitRow(self, self.table, number, line)
            kept = typed.get(self._identity(line))
            if kept and not line.problem:
                if kept[1] in self.base_units:
                    row.base_var.set(kept[1])
                row.factor_var.set(kept[0])
            self.rows.append(row)
        self._tidy_apply_buttons()
        self._fit_description()

        self.summary_label.configure(text=self._summary(analysis))
        if any(not row.line.problem for row in self.rows):
            self.save_button.configure(state="normal")

    def _summary(self, analysis: InvoiceUnits) -> str:
        total = len(analysis.lines) + analysis.base_line_count
        if not analysis.lines:
            if total == 0:
                return "Nothing to convert: the invoice has no lines."
            return (f"Nothing to convert: all {total} line{'s' if total != 1 else ''} "
                    f"{'are' if total != 1 else 'is'} already in base units.")
        count = len(analysis.lines)
        text = (f"Invoice {analysis.invoice_number or '(no number)'} · {count} "
                f"line{'s' if count != 1 else ''} need{'s' if count == 1 else ''} converting")
        if analysis.base_line_count:
            text += f" · {analysis.base_line_count} already in base units"
        text += f"\nBase units: {', '.join(self.base_units)}"
        if self.config.decimal_separator not in (",", "."):
            text += ("\nChoose the decimal separator below first: without it "
                     "2,000 could be two or two thousand.")
        return text

    def _fit_description(self) -> None:
        """Wrap the descriptions to the width the other columns leave free."""
        table = self.table
        table.update_idletasks()
        columns, _rows = table.grid_size()
        others = sum(
            max((w.winfo_reqwidth() for w in table.grid_slaves(column=column)), default=0)
            + 2 * CELL_PADX
            for column in range(columns) if column != DESCRIPTION_COLUMN)
        free = table.winfo_width() - others - 2 * CELL_PADX
        # CTkLabel scales wraplength itself; winfo_* are real pixels.
        wrap = max(MIN_DESCRIPTION_WIDTH, int(free / table._get_widget_scaling()))
        if wrap == self.description_wrap:
            return  # wrapping changes the height, which fires <Configure> again
        self.description_wrap = wrap
        for row in self.rows:
            row.description_label.configure(wraplength=wrap)

    def _tidy_apply_buttons(self) -> None:
        """Hide "Apply to all" where no other line shares the unit."""
        counts: dict[str, int] = {}
        for row in self.rows:
            key = row.line.unit.strip().casefold()
            counts[key] = counts.get(key, 0) + 1
        for row in self.rows:
            if counts[row.line.unit.strip().casefold()] < 2:
                row.apply_button.grid_remove()

    # ── Actions ─────────────────────────────────────────

    def apply_to_all(self, row_index: int) -> None:
        """Copy one row's factor into the empty rows with the same unit.

        Only empty rows, and only their fields: a box of 12 and a box of 24
        share a unit, so every filled row was a decision and every copied one
        still has to be looked at before saving.
        """
        source = self.rows[row_index]
        choice = source.choice()
        if choice is None:
            self.app.status_label.configure(text="Enter a factor on that line first.")
            return
        unit = source.line.unit.strip().casefold()
        filled = 0
        for row in self.rows:
            if (row is not source and not row.line.problem
                    and row.line.unit.strip().casefold() == unit
                    and not row.factor_var.get().strip()):
                row.base_var.set(source.base_var.get())
                row.factor_var.set(source.factor_var.get())
                filled += 1
        self.app.status_label.configure(
            text=f'Filled {filled} more "{source.line.unit}" line{"s" if filled != 1 else ""}; '
                 f"check them before saving.")

    def missing_rows(self) -> list[UnitRow]:
        """Rows that will be written unchanged: no usable factor."""
        return [row for row in self.rows if row.choice() is None]

    def save_to(self, output_path: str) -> bool:
        """Write the converted copy. No dialogs, so it can be driven headlessly."""
        status = self.app.status_label
        choices = {row.line.index: row.choice() for row in self.rows if row.choice()}
        if not choices or self.analysis is None:
            status.configure(text="Not saved: enter a factor for at least one line.")
            return False
        store = self.app.factor_store if self.remember_var.get() else None
        try:
            count = save_converted(self.app.xml_path, output_path, self.config,
                                   self.analysis, choices, store)
        except Exception as exc:
            status.configure(text=f"Not saved: {exc}")
            return False
        # Re-read so the rows show what is now remembered. The typed factors
        # are dropped on purpose: they have been used.
        self.refresh(keep_typed=False)
        text = (f"Saved {os.path.basename(output_path)}: "
                f"{count} line{'s' if count != 1 else ''} converted.")
        if store is not None and store.error:
            text += f" Factors were not remembered: {store.error}."
        status.configure(text=text)
        return True

    def _on_save_clicked(self) -> None:
        if not self.app.xml_path:
            return
        suggested = suggest_output_path(self.app.xml_path)
        path = filedialog.asksaveasfilename(
            title="Save converted XML",
            defaultextension=".xml",
            filetypes=[("XML Files", "*.xml")],
            initialdir=os.path.dirname(suggested),
            initialfile=os.path.basename(suggested),
        )
        if not path:
            return
        missing = self.missing_rows()
        if missing:
            listed = "\n".join(
                f"  {row.line.code or '—'}  {row.line.quantity_text} {row.line.unit}"
                for row in missing[:15])
            more = f"\n  … and {len(missing) - 15} more" if len(missing) > 15 else ""
            if not messagebox.askyesno(
                    "Lines left unconverted",
                    f"{len(missing)} line(s) have no factor and will be written "
                    f"unchanged:\n\n{listed}{more}\n\nSave anyway?"):
                return
        if not self.save_to(path):
            messagebox.showerror("Not saved", self.app.status_label.cget("text"))
