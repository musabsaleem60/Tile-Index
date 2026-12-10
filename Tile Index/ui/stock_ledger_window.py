"""Stock history and reconciliation for all five inventory categories."""

from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlencode

import customtkinter as ctk

from desktop_client.api_client import ApiClientError
from desktop_client.session import api_client
from ui.theme import COLORS, FONTS, SIZES
from utils.currency import format_currency
from utils.datetime_format import format_business_datetime
from utils.grade_constants import VALID_GRADES


CATEGORIES = {
    "Tiles": "tile",
    "Accessories": "accessory",
    "Loose Pcs": "loose_pcs",
    "Sanitary": "sanitary",
    "Master Sanitary": "master_sanitary",
}
CATEGORY_LABELS = {key: label for label, key in CATEGORIES.items()}
MOVEMENTS = ("Stock In", "Stock Out", "Sale", "Void", "Return", "Exchange In", "Exchange Out", "Opening")
ALL_PRODUCTS = "All products"
ALL_BRANCHES = "All branches"
PAGE_SIZE = 100


def quantity(value, category, pack):
    if category != "tile" or not pack:
        return str(value)
    boxes, pieces = divmod(abs(value), pack)
    units = f"{boxes} bx + {pieces} pc"
    return f"-({units})" if value < 0 else units


class StockLedgerWindow:
    def __init__(self, parent, current_user):
        self.parent = parent
        self.current_user = current_user
        self.products = {}
        self.branches = {}
        self.offset = 0
        self.applied_filters = None
        self.setup_ui()
        self.apply_filters()

    def setup_ui(self):
        page = ctk.CTkFrame(self.parent, fg_color=COLORS["app_bg"])
        page.pack(fill=tk.BOTH, expand=True, padx=14, pady=10)
        page.grid_columnconfigure(1, weight=1)
        page.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(page, text="Stock Ledger", font=FONTS["section"], anchor="w").grid(
            row=0, column=0, columnspan=2, sticky="ew", pady=(0, 8),
        )
        filters = ctk.CTkScrollableFrame(page, width=205, fg_color=COLORS["surface"])
        filters.grid(row=1, column=0, sticky="nsew", padx=(0, 12))
        filters.grid_columnconfigure(0, weight=1)

        self.category = self.combo(filters, "Category", list(CATEGORIES), "Tiles", 0)
        self.category.bind("<<ComboboxSelected>>", self.change_category)
        self.search = self.field(filters, "Product search", "Name, size, color or code", 1)
        self.search.bind("<Return>", lambda _event: self.apply_filters())
        self.product = self.combo(filters, "Product", [ALL_PRODUCTS], ALL_PRODUCTS, 2)
        self.product.bind("<<ComboboxSelected>>", lambda _event: self.apply_filters())
        self.branch = self.combo(filters, "Branch", [ALL_BRANCHES], ALL_BRANCHES, 3)
        self.grade = self.combo(filters, "Tile grade", ["All grades", *VALID_GRADES], "All grades", 4)
        self.date_from = self.field(filters, "From date", "YYYY-MM-DD", 5)
        self.date_to = self.field(filters, "To date", "YYYY-MM-DD", 6)
        self.movement = self.combo(filters, "Movement", ["All movements", *MOVEMENTS], "All movements", 7)
        self.order = self.combo(filters, "Order", ["Newest first", "Oldest first"], "Newest first", 8)
        ctk.CTkButton(filters, text="Apply filters", command=self.apply_filters).grid(
            row=18, column=0, sticky="ew", padx=6, pady=(12, 6),
        )

        results = ctk.CTkFrame(page, fg_color=COLORS["surface"])
        results.grid(row=1, column=1, sticky="nsew")
        results.grid_columnconfigure(0, weight=1)
        results.grid_rowconfigure(2, weight=1)
        self.summary = ctk.CTkLabel(
            results, text="", anchor="w", justify="left", wraplength=720, font=FONTS["small_bold"],
        )
        self.summary.grid(row=0, column=0, sticky="ew", padx=10, pady=(6, 0))
        self.status = ctk.CTkLabel(results, text="", anchor="w", font=FONTS["small"])
        self.status.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 6))
        table = tk.Frame(results, background=COLORS["surface"])
        table.grid(row=2, column=0, sticky="nsew", padx=8)
        table.grid_rowconfigure(0, weight=1)
        table.grid_columnconfigure(0, weight=1)

        columns = (
            ("date", "Date and time", 146), ("product", "Product", 210), ("movement", "Movement", 100),
            ("branch", "Branch", 132), ("grade", "Grade", 100), ("category", "Category", 104), ("ref", "Reference", 238),
            ("in", "Qty In", 94), ("out", "Qty Out", 94), ("grade_qty", "Grade balance", 105),
            ("branch_qty", "Branch balance", 106), ("total_qty", "All branches", 106),
            ("user", "User", 85), ("rate", "Rate", 340), ("total", "Line total", 135),
        )
        self.tree = ttk.Treeview(table, columns=[col for col, _, _ in columns], show="headings")
        self.tree.column("#0", width=0, minwidth=0, stretch=False)
        for col, heading, width in columns:
            self.tree.heading(col, text=heading)
            self.tree.column(col, width=width, minwidth=width, stretch=False)
        self.tree.grid(row=0, column=0, sticky="nsew")
        yscroll = ttk.Scrollbar(table, orient=tk.VERTICAL, command=self.tree.yview)
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll = ttk.Scrollbar(table, orient=tk.HORIZONTAL, command=self.tree.xview)
        xscroll.grid(row=1, column=0, sticky="ew")
        self.tree.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.tree.bind("<<TreeviewSelect>>", self.show_reference)
        self.reference = ctk.CTkLabel(results, text="", anchor="w", wraplength=760, justify="left", font=FONTS["small"])
        self.reference.grid(row=3, column=0, sticky="ew", padx=10)

        buttons = ctk.CTkFrame(results, fg_color="transparent")
        buttons.grid(row=4, column=0, sticky="ew", padx=8, pady=6)
        self.previous = ctk.CTkButton(buttons, text="Previous", width=88, command=lambda: self.page_by(-1))
        self.previous.pack(side=tk.LEFT, padx=(0, 6))
        self.next = ctk.CTkButton(buttons, text="Next", width=76, command=lambda: self.page_by(1))
        self.next.pack(side=tk.LEFT)
        self.export = ctk.CTkButton(buttons, text="Export to Excel", command=self.export_excel)
        self.export.pack(side=tk.RIGHT)

    @staticmethod
    def label(parent, text, row):
        ctk.CTkLabel(parent, text=text, anchor="w", font=FONTS["small_bold"]).grid(
            row=row * 2, column=0, sticky="ew", padx=6, pady=(5, 0),
        )

    def combo(self, parent, label, values, default, row):
        self.label(parent, label, row)
        widget = ttk.Combobox(parent, values=values, state="readonly", width=24)
        widget.set(default)
        widget.grid(row=row * 2 + 1, column=0, sticky="ew", padx=6)
        return widget

    def field(self, parent, label, placeholder, row):
        self.label(parent, label, row)
        widget = ctk.CTkEntry(parent, placeholder_text=placeholder, height=SIZES["input_height"])
        widget.grid(row=row * 2 + 1, column=0, sticky="ew", padx=6)
        return widget

    def change_category(self, _event=None):
        self.product.set(ALL_PRODUCTS)
        self.grade.set("All grades")
        self.grade.configure(state="readonly" if self.category.get() == "Tiles" else "disabled")
        self.apply_filters()

    def apply_filters(self):
        category = CATEGORIES[self.category.get()]
        search = self.search.get().strip()
        params = {"category": category}
        if search:
            params["search"] = search
        try:
            if not self.branches:
                rows = api_client.get("/catalog/branches")
                self.branches = {row["name"]: row["id"] for row in rows}
                restricted = self.current_user.role != "admin" and self.current_user.branch_id is not None
                choices = list(self.branches) if restricted else [ALL_BRANCHES, *self.branches]
                self.branch.configure(values=choices)
                if choices:
                    self.branch.set(choices[0])
            product_rows = api_client.get("/stock-ledger/products?" + urlencode(params))
            self.products = {f"{row['product']} ({row['product_id']})": row["product_id"] for row in product_rows}
            self.product.configure(values=[ALL_PRODUCTS, *self.products])
            if self.product.get() not in self.products:
                self.product.set(ALL_PRODUCTS)
            if self.product.get() in self.products:
                params["product_id"] = self.products[self.product.get()]
            if self.branch.get() in self.branches:
                params["branch_id"] = self.branches[self.branch.get()]
            if category == "tile" and self.grade.get() != "All grades":
                params["grade"] = self.grade.get()
            if self.movement.get() != "All movements":
                params["movement"] = self.movement.get()
            for name, field in (("date_from", self.date_from), ("date_to", self.date_to)):
                if field.get().strip():
                    params[name] = field.get().strip()
            params["newest"] = str(self.order.get() == "Newest first").lower()
            self.refresh_page(params, 0)
        except ApiClientError as exc:
            self.show_error(exc)

    def page_by(self, pages):
        if not self.applied_filters:
            return
        try:
            self.refresh_page(self.applied_filters, self.offset + pages * PAGE_SIZE)
        except ApiClientError as exc:
            self.show_error(exc)

    def refresh_page(self, params, offset):
        data = api_client.get("/stock-ledger?" + urlencode(dict(params, offset=offset, limit=PAGE_SIZE)))
        if "product_id" in params:
            summary = api_client.get("/stock-ledger/summary?" + urlencode(params))
            self.show_summary(summary)
        else:
            self.summary.configure(text="Select a product to see opening, closing and live stock.", text_color=COLORS["text_muted"])

        filters_changed = params != self.applied_filters
        self.applied_filters = params.copy()
        self.offset = offset
        self.tree.delete(*self.tree.get_children())
        self.references = {}
        for row in data["entries"]:
            self.insert_row(row, "branch_id" not in params)
        if filters_changed:
            self.tree.xview_moveto(0)
        self.tree.yview_moveto(0)
        self.reference.configure(text="")
        count = len(data["entries"])
        self.status.configure(
            text=f"Rows {offset + 1:,}–{offset + count:,}" if count else "No movements match these filters.",
            text_color=COLORS["text_muted"],
        )
        self.previous.configure(state="normal" if offset else "disabled")
        self.next.configure(state="normal" if data["has_more"] else "disabled")
        self.export.configure(state="normal")

    def show_summary(self, summary):
        def qty(key):
            return quantity(summary[key], summary["category"], summary["pack"])

        differences = [
            f"{row['branch']}" + (f" / {row['grade']}" if row["grade"] else "")
            + f" ({'+' if row['difference'] > 0 else ''}"
            + quantity(row["difference"], summary["category"], summary["pack"]) + ")"
            for row in summary["details"] if row["difference"]
        ]
        status = "Mismatch (live minus ledger)  " + " · ".join(differences) if differences else "Match"
        text = (
            f"Opening {qty('opening_qty')}   |   In {qty('qty_in')}   |   Out {qty('qty_out')}\n"
            f"Closing {qty('closing_qty')}   |   Live {qty('live_qty')}   |   {status}"
        )
        self.summary.configure(text=text, text_color=COLORS["danger"] if differences else COLORS["text"])

    def insert_row(self, row, all_branches):
        category, pack = row["category"], row["pack"]

        def qty(key):
            return quantity(row[key], category, pack)

        rates = [
            format_currency(row[key], grouping=True) + unit
            for key, unit in (("unit_price", ""), ("rate_per_box", "/box"), ("rate_per_piece", "/pc"))
            if row[key] is not None
        ]
        reference = row["reference"]
        if row["snapshot_at"]:
            reference += " · snapshot " + format_business_datetime(row["snapshot_at"])
        identity = self.tree.insert("", tk.END, values=(
            format_business_datetime(row["occurred_at"]), row["product"], row["movement"], row["branch"],
            row["grade"], CATEGORY_LABELS[category], reference, qty("qty_in"), qty("qty_out"),
            qty("grade_balance") if category == "tile" else "", qty("branch_balance"),
            qty("total_balance") if all_branches else "", row["username"] or "", "  |  ".join(rates),
            format_currency(row["line_total"], grouping=True) if row["line_total"] is not None else "",
        ))
        self.references[identity] = reference

    def show_reference(self, _event=None):
        selection = self.tree.selection()
        self.reference.configure(text=self.references.get(selection[0], "") if selection else "")

    def show_error(self, exc):
        self.applied_filters = None
        self.tree.delete(*self.tree.get_children())
        self.reference.configure(text="")
        self.summary.configure(text="")
        for button in (self.previous, self.next, self.export):
            button.configure(state="disabled")
        self.status.configure(text=str(exc), text_color=COLORS["danger"])

    def export_excel(self):
        if not self.applied_filters:
            return
        path = filedialog.asksaveasfilename(
            parent=self.parent, defaultextension=".xlsx", initialfile="stock-ledger.xlsx",
            filetypes=[("Excel workbook", "*.xlsx")],
        )
        if not path:
            return
        try:
            result = api_client.download("/stock-ledger/export?" + urlencode(self.applied_filters))
            Path(path).write_bytes(result)
        except (ApiClientError, OSError) as exc:
            messagebox.showerror("Excel export", str(exc), parent=self.parent)
