import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from upande_coffee import parchment
from upande_coffee.post_harvest import anaerobic, bins, moisture, routes
from upande_coffee.stock import apply_coffee_defaults


# Fallback only — real capacity lives on Drying Table.capacity_debes so ops can
# set it per table without a code change.
DEFAULT_TABLE_CAPACITY_DEBES = 50


def _settings():
    s = frappe.get_cached_doc("Coffee Settings")
    if not (s.cherry_item and s.wet_mill_warehouse and s.get("drying_tables_warehouse")):
        frappe.throw(
            _("Set Cherry Item, Wet Mill Warehouse and Drying Tables Warehouse in Coffee Settings.")
        )
    return s


def _company(settings):
    return frappe.db.get_value("Warehouse", settings.wet_mill_warehouse, "company")


def _table_capacity(drying_table):
    cap = frappe.db.get_value("Drying Table", drying_table, "capacity_debes")
    return int(cap) if cap and int(cap) > 0 else DEFAULT_TABLE_CAPACITY_DEBES


def _debes_on_table(drying_table, exclude_assignment=None):
    """Debes physically sitting on a table right now.

    Derived from every live Drying Assignment row that names the table, NOT
    from Drying Table.current_debes — that field is a last-write-wins cache
    (each assignment overwrote it), so a table loaded by two batches reported
    only the most recent one and silently accepted well over its capacity.
    """
    return flt(
        frappe.db.sql(
            """
            SELECT COALESCE(SUM(dte.debes_quantity), 0)
            FROM `tabDrying Table Entry` dte
            JOIN `tabDrying Assignment` da ON da.name = dte.parent
            WHERE dte.drying_table = %(table)s
              AND dte.parenttype = 'Drying Assignment'
              AND da.docstatus < 2
              AND da.drying_status != 'Completed'
              AND da.name != %(exclude)s
            """,
            {"table": drying_table, "exclude": exclude_assignment or ""},
        )[0][0]
    )


class DryingAssignment(Document):
    def validate(self):
        self._validate_tables()
        self._calculate_totals()
        if self.drying_status == "Completed":
            self._validate_completion()

    def _validate_tables(self):
        if not self.table_assignments:
            frappe.throw(_("At least one drying table must be assigned."))
        routes.check_rows(self)

        # A table may legitimately appear on several rows (different coffee
        # types on the same table) and be shared with other live assignments.
        # Only the total across all of them is capped.
        wanted = {}
        for row in self.table_assignments:
            if not row.drying_table:
                frappe.throw(_("Row {0}: Drying Table is required.").format(row.idx))
            if flt(row.debes_quantity) < 0:
                frappe.throw(_("Row {0}: Debes cannot be negative.").format(row.idx))
            if flt(row.debes_quantity) > 0:
                if not row.coffee_type:
                    frappe.throw(_("Row {0}: Coffee Type is required.").format(row.idx))
                # fails early, at save, for a coffee type with no Parchment Type
                parchment.parchment_type_for(row.coffee_type)
            wanted.setdefault(row.drying_table, []).append(row)

        if self.drying_status == "Completed":
            # These rows are the original placement, already excluded from
            # every OTHER document's _debes_on_table() the moment drying_status
            # flips to Completed (see that function's own filter). Re-checking
            # capacity here would compare this doc's own (already-placed, never
            # changing) debes against whatever has since filled the table while
            # this assignment sat waiting to be submitted — a guaranteed false
            # "table full" the longer a Completed assignment goes un-submitted.
            return

        for drying_table, rows in wanted.items():
            capacity = _table_capacity(drying_table)
            already_on_table = _debes_on_table(drying_table, exclude_assignment=self.name)
            adding = sum(flt(r.debes_quantity) for r in rows)

            if already_on_table + adding > capacity:
                free = max(0, capacity - already_on_table)
                frappe.throw(
                    _(
                        "Drying Table {0} holds {1} of {2} debes — only {3} free, "
                        "but row {4} adds {5}."
                    ).format(
                        drying_table,
                        flt(already_on_table, 0),
                        capacity,
                        flt(free, 0),
                        ", ".join(str(r.idx) for r in rows),
                        flt(adding, 0),
                    )
                )

    def _validate_completion(self):
        if not self.removal_mode:
            frappe.throw(_("Please select a Removal Mode on the 'Remove Batch' tab before marking as Completed."))
        if self.removal_mode == "Full Batch":
            if self.full_batch_bin_entries:
                # Multi-bin mode: validate each row
                for row in self.full_batch_bin_entries:
                    if not row.weight_kg or row.weight_kg <= 0:
                        frappe.throw(_("Bin Destinations row {0}: Weight (kg) is required.").format(row.idx))
                    if not row.target_bin:
                        frappe.throw(_("Bin Destinations row {0}: Target Bin is required.").format(row.idx))
            else:
                # Single-bin mode
                if not self.full_batch_final_weight or self.full_batch_final_weight <= 0:
                    frappe.throw(_("Final Weight is required for Full Batch removal."))
                if not self.full_batch_target_bin:
                    frappe.throw(_("Target Bin is required for Full Batch removal."))
        elif self.removal_mode == "Per Table":
            if not self.table_removals:
                frappe.throw(_("Please add at least one row in Per-Table Removal."))
            for row in self.table_removals:
                if not row.final_weight_kg or row.final_weight_kg <= 0:
                    frappe.throw(
                        _("Row {0}: Final Weight is required.").format(row.idx)
                    )
                if not row.target_bin:
                    frappe.throw(
                        _("Row {0}: Target Bin is required.").format(row.idx)
                    )
        elif self.removal_mode == "Per Coffee Type":
            if not self.type_removals:
                frappe.throw(_("Please add at least one row in Per-Coffee-Type Removal."))
            for row in self.type_removals:
                if not row.coffee_type:
                    frappe.throw(_("Row {0}: Coffee Type is required.").format(row.idx))
                if not row.final_weight_kg or row.final_weight_kg <= 0:
                    frappe.throw(_("Row {0}: Final Weight is required.").format(row.idx))
                if not row.target_bin:
                    frappe.throw(_("Row {0}: Target Bin is required.").format(row.idx))
        # every dry weight must name the parchment type it is stocked as,
        # and go to an in-use bin of that type with room for it
        bins.check_targets(self.removal_by_item_bin())

    def _calculate_totals(self):
        # Wet parchment on the tables, by the stocks sheet's kg-per-debe.
        # Nobody weighed it before (initial_weight_kg was always 0), so yield
        # and loss could never be worked out; a typed weight is kept.
        for row in self.table_assignments:
            if not flt(row.initial_weight_kg) and row.coffee_type and flt(row.debes_quantity):
                ptype = parchment.parchment_type_for(row.coffee_type)
                row.initial_weight_kg = flt(flt(row.debes_quantity) * parchment.kg_per_debe(ptype), 2)

        self.total_debes = sum(row.debes_quantity or 0 for row in self.table_assignments)
        self.total_initial_weight_kg = sum(row.initial_weight_kg or 0 for row in self.table_assignments)

        if self.removal_mode == "Full Batch":
            if self.full_batch_bin_entries:
                self.total_final_weight_kg = sum(row.weight_kg or 0 for row in self.full_batch_bin_entries)
            else:
                self.total_final_weight_kg = self.full_batch_final_weight or 0
        elif self.removal_mode == "Per Table":
            self.total_final_weight_kg = sum(row.final_weight_kg or 0 for row in (self.table_removals or []))
        elif self.removal_mode == "Per Coffee Type":
            self.total_final_weight_kg = sum(row.final_weight_kg or 0 for row in (self.type_removals or []))
        else:
            self.total_final_weight_kg = 0

        if self.total_initial_weight_kg > 0:
            self.yield_percentage = (self.total_final_weight_kg / self.total_initial_weight_kg) * 100
            self.milling_loss_kg = self.total_initial_weight_kg - self.total_final_weight_kg
        if self.batch:
            batch_qty = frappe.db.get_value("Batch", self.batch, "batch_qty") or 0
            self.batch_qty = batch_qty

    # ── what is on the tables / what comes off ─────────────────────────────

    def loaded_by_item(self):
        """{parchment item: wet kg} this assignment put on the tables."""
        out = {}
        for row in self.table_assignments:
            if row.coffee_type and flt(row.initial_weight_kg) > 0:
                item = parchment.item_for_type(parchment.parchment_type_for(row.coffee_type))
                out[item] = flt(out.get(item, 0) + flt(row.initial_weight_kg), 3)
        return out

    def _single_type(self, what):
        types = {r.coffee_type for r in self.table_assignments if r.coffee_type and flt(r.debes_quantity)}
        if len(types) != 1:
            frappe.throw(
                _("{0}: this batch dried {1} coffee types ({2}), so say which type each weight is.").format(
                    what, len(types), ", ".join(sorted(types)) or "-"
                )
            )
        return types.pop()

    def _table_type(self, drying_table, row_idx):
        types = {
            r.coffee_type
            for r in self.table_assignments
            if r.drying_table == drying_table and r.coffee_type and flt(r.debes_quantity)
        }
        if len(types) != 1:
            frappe.throw(
                _("Per-Table Removal row {0}: table {1} held {2} — set the Coffee Type on the row.").format(
                    row_idx, drying_table, ", ".join(sorted(types)) or _("no coffee")
                )
            )
        return types.pop()

    def removal_by_item_bin(self):
        """{(parchment item, bin): dry kg} going to the bins."""
        rows = []  # (coffee type, bin, kg)
        if self.removal_mode == "Full Batch":
            if self.full_batch_bin_entries:
                for r in self.full_batch_bin_entries:
                    if flt(r.weight_kg) > 0 and r.target_bin:
                        ctype = r.coffee_type or self._single_type(_("Bin Destinations row {0}").format(r.idx))
                        rows.append((ctype, r.target_bin, flt(r.weight_kg)))
            elif self.full_batch_target_bin and flt(self.full_batch_final_weight) > 0:
                rows.append((self._single_type(_("Full Batch")), self.full_batch_target_bin,
                    flt(self.full_batch_final_weight)))
        elif self.removal_mode == "Per Table":
            for r in self.table_removals or []:
                if flt(r.final_weight_kg) > 0 and r.target_bin:
                    ctype = r.get("coffee_type") or self._table_type(r.drying_table, r.idx)
                    rows.append((ctype, r.target_bin, flt(r.final_weight_kg)))
        elif self.removal_mode == "Per Coffee Type":
            for r in self.type_removals or []:
                if flt(r.final_weight_kg) > 0 and r.target_bin:
                    rows.append((r.coffee_type, r.target_bin, flt(r.final_weight_kg)))

        loaded_types = {
            parchment.parchment_type_for(r.coffee_type)
            for r in self.table_assignments
            if r.coffee_type and flt(r.debes_quantity)
        }
        out = {}
        for ctype, target_bin, kg in rows:
            ptype = parchment.parchment_type_for(ctype)
            if ptype not in loaded_types:
                frappe.throw(
                    _("{0} kg of {1} is going to {2}, but no {1} was put on this batch's tables.").format(
                        kg, ctype, target_bin
                    )
                )
            key = (parchment.item_for_type(ptype), target_bin)
            out[key] = out.get(key, 0) + kg
        return out

    # ── loading: cherry -> wet parchment on the tables ─────────────────────

    def on_update(self):
        # NOTE: was named `on_save`, which Frappe never calls (the real hook
        # is `on_update`) — table occupancy silently never updated on either
        # draft save or submit.
        self._update_drying_table_status()
        if self.docstatus == 0:
            self.sync_tables_stock()

    def sync_tables_stock(self):
        """Keep the 'load' Stock Entry equal to what the rows put on the tables.

        The day's cherry is pulped and spread on the tables the day it
        arrives, so the moment debes are on a table the cherry is no longer
        in the wet mill (the stocks sheet's wet-mill column is always empty).
        One Stock Entry per assignment: the batch's remaining cherry out of
        the wet mill, wet parchment by type into the drying tables warehouse
        (debes x kg per debe). Editing the rows re-posts it."""
        if self.tables_loaded and not self.load_stock_entry:
            return  # placed before go-live: covered by the opening stock
        want = self.loaded_by_item()
        if self.load_stock_entry:
            if _targets(self.load_stock_entry) == want and routes.loaded_from(self) == routes.source_warehouse(self):
                return
            old_source = routes.loaded_from(self)
            _cancel_entry(self.load_stock_entry)
            self._stamp(tables_loaded=0, load_stock_entry=None)
            anaerobic.refresh(routes.container_of(self))
            # the container it was first loaded from (if it changed) gets its cherry back
            old_container = old_source and frappe.db.get_value("Anaerobic Container", {"warehouse": old_source})
            if old_container and old_container != routes.container_of(self):
                anaerobic.refresh(old_container)
        if not want:
            return
        se = _make_load_entry(self, want)
        self._stamp(tables_loaded=1, load_stock_entry=se.name)

    def _stamp(self, **values):
        self.db_set(values, update_modified=False)

    def _update_drying_table_status(self):
        for drying_table in {r.drying_table for r in self.table_assignments if r.drying_table}:
            _refresh_drying_table(drying_table)

    def before_submit(self):
        if self.drying_status != "Completed":
            frappe.throw(_("Cannot submit: Drying status must be 'Completed' before submitting."))
        if not self.completed_drying:
            frappe.throw(_("Please check 'Drying Completed' before submitting."))
        self._validate_completion()
        moisture.warn_before_off(self)

    def on_submit(self):
        pass  # handled by doc_events hook

    def on_cancel(self):
        # A weighbridge allocation that took coffee off these tables (and may
        # have submitted this assignment) can only be cancelled once this one
        # is: the office cancels the assignment first, then the allocation.
        self.ignore_linked_doctypes = ("Coffee Weighbridge Allocation",)
        self._update_drying_table_status()

    def on_trash(self):
        if self.load_stock_entry:
            _cancel_entry(self.load_stock_entry)


def _targets(stock_entry):
    out = {}
    for r in frappe.get_all(
        "Stock Entry Detail",
        filters={"parent": stock_entry, "t_warehouse": ["is", "set"]},
        fields=["item_code", "qty"],
    ):
        out[r.item_code] = flt(out.get(r.item_code, 0) + flt(r.qty), 3)
    if frappe.db.get_value("Stock Entry", stock_entry, "docstatus") != 1:
        return None
    return out


def _cancel_entry(stock_entry):
    if stock_entry and frappe.db.exists("Stock Entry", stock_entry):
        se = frappe.get_doc("Stock Entry", stock_entry)
        if se.docstatus == 1:
            se.flags.ignore_links = True
            se.cancel()


def _new_entry(entry_type, posting_date, remarks, company, posting_time="12:00:00"):
    se = frappe.new_doc("Stock Entry")
    se.stock_entry_type = entry_type
    se.company = company
    se.posting_date = posting_date or frappe.utils.today()
    # Without set_posting_time Frappe silently overwrites posting_date with
    # the submit-time moment, misdating anything submitted a day later.
    se.set_posting_time = 1
    se.posting_time = posting_time
    se.remarks = remarks
    return se


def _parchment_row(item, qty, **wh):
    # Coffee stock carries no cost (cherry is received at zero value), and a
    # Repack with several finished items needs its rates set by hand on v16.
    return dict(item_code=item, qty=flt(qty, 3), uom="Kilogram", is_finished_item=1,
        set_basic_rate_manually=1, basic_rate=0, allow_zero_valuation_rate=1, **wh)


def _make_load_entry(doc, want):
    settings = _settings()
    # the wet mill, or for an anaerobic assignment the container being emptied
    source = routes.source_warehouse(doc) or settings.wet_mill_warehouse
    cherry = _get_batch_stock(doc.batch, source) if doc.batch else 0
    se = _new_entry(
        "Repack" if cherry > 0 else "Material Receipt",
        doc.start_date,
        f"Drying Assignment {doc.name}: loaded onto the tables",
        _company(settings),
        # after that day's pickups (posted 12:00), before a same-day removal
        posting_time="13:00:00",
    )
    if cherry > 0:
        se.append("items", {
            "item_code": settings.cherry_item, "qty": cherry, "uom": "Kilogram",
            "s_warehouse": source, "batch_no": doc.batch,
            "use_serial_batch_fields": 1, "allow_zero_valuation_rate": 1,
        })
    for item, kg in want.items():
        se.append("items", _parchment_row(item, kg, t_warehouse=settings.drying_tables_warehouse))
    apply_coffee_defaults(se)
    se.insert(ignore_permissions=True)
    se.submit()
    anaerobic.refresh(routes.container_of(doc))
    return se


# ── removal: tables -> bins ─────────────────────────────────────────────


def on_submit_create_repack(doc, method):
    """Dry parchment off the tables into the bins, by type.

    Takes off the tables exactly what this assignment put there (wet kg by
    type) and puts the weighed dry kg into each bin, each type as its own
    item, so the bins can be counted against the factory's P1/P2/P3/PL/
    Mbuni/Naturals bin counts. The difference is the drying loss."""
    if doc.repack_created:
        frappe.msgprint(_("Repack entry already created for this drying assignment."))
        return
    settings = _settings()
    if not doc.tables_loaded:
        doc.sync_tables_stock()  # a draft from before loading existed

    taken = doc.loaded_by_item()
    to_bins = doc.removal_by_item_bin()
    if not taken:
        frappe.throw(_("No debes on this assignment's tables. Cannot move anything to the bins."))
    if not to_bins:
        frappe.throw(_("No final weights or target bins found. Cannot create repack entry."))

    se = _new_entry("Repack", doc.end_date, f"Drying Assignment {doc.name}: tables -> bins",
        _company(settings), posting_time="14:00:00")
    for item, kg in taken.items():
        se.append("items", {
            "item_code": item, "qty": kg, "uom": "Kilogram",
            "s_warehouse": settings.drying_tables_warehouse, "allow_zero_valuation_rate": 1,
        })
    for (item, target_bin), kg in to_bins.items():
        se.append("items", _parchment_row(item, kg, t_warehouse=target_bin))

    try:
        apply_coffee_defaults(se)
        se.insert(ignore_permissions=True)
        se.submit()
    except Exception as e:
        frappe.throw(_("Failed to create Repack Entry: {0}").format(str(e)))

    frappe.db.set_value(
        "Drying Assignment",
        doc.name,
        {"repack_created": 1, "linked_repack_entry": se.name},
        update_modified=False,
    )
    # Release this assignment's share of each table — anything another live
    # assignment still has on it stays counted.
    for drying_table in {r.drying_table for r in doc.table_assignments if r.drying_table}:
        _refresh_drying_table(drying_table)

    frappe.msgprint(
        _("Repack Entry {0} created: {1} kg dry parchment to the bins.").format(
            se.name, flt(sum(to_bins.values()), 2)
        ),
        indicator="green",
        title=_("Drying Complete"),
    )


def on_cancel_reverse_repack(doc, method):
    """Cancel undoes both moves: bins back to tables, tables back to cherry."""
    _cancel_entry(doc.linked_repack_entry)
    _cancel_entry(doc.load_stock_entry)
    anaerobic.refresh(routes.container_of(doc))
    frappe.db.set_value(
        "Drying Assignment",
        doc.name,
        {"repack_created": 0, "linked_repack_entry": None, "tables_loaded": 0, "load_stock_entry": None},
        update_modified=False,
    )
    for drying_table in {r.drying_table for r in doc.table_assignments if r.drying_table}:
        _refresh_drying_table(drying_table)


def _refresh_drying_table(drying_table):
    """Recompute a table's occupancy from the live assignments that name it.

    Called after any assignment save/submit/cancel. Because it re-derives
    rather than overwrites, a table shared by two batches stays Occupied with
    the correct running total when only one of them is completed.
    """
    if not frappe.db.exists("Drying Table", drying_table):
        return

    rows = frappe.db.sql(
        """
        SELECT da.batch, da.start_date, dte.coffee_type, dte.debes_quantity
        FROM `tabDrying Table Entry` dte
        JOIN `tabDrying Assignment` da ON da.name = dte.parent
        WHERE dte.drying_table = %s
          AND dte.parenttype = 'Drying Assignment'
          AND da.docstatus < 2
          AND da.drying_status != 'Completed'
        ORDER BY da.start_date ASC
        """,
        drying_table,
        as_dict=True,
    )

    total = sum(flt(r.debes_quantity) for r in rows)
    if not rows or total <= 0:
        frappe.db.set_value(
            "Drying Table",
            drying_table,
            {
                "status": "Available",
                "current_batch": None,
                "current_coffee_type": None,
                "current_debes": 0,
                "date_loaded": None,
            },
            update_modified=False,
        )
        return

    batches = sorted({r.batch for r in rows if r.batch})
    types = sorted({r.coffee_type for r in rows if r.coffee_type})
    frappe.db.set_value(
        "Drying Table",
        drying_table,
        {
            "status": "Occupied",
            # Several batches can share a table; the Link field can only name
            # one, so it shows the oldest and current_debes carries the total.
            "current_batch": rows[0].batch,
            "current_coffee_type": types[0] if len(types) == 1 else "",
            "current_debes": int(total),
            "date_loaded": rows[0].start_date,
        },
        update_modified=False,
    )
    if len(batches) > 1:
        frappe.msgprint(
            _("Drying Table {0} now holds {1} debes from {2} batches.").format(
                drying_table, int(total), len(batches)
            ),
            indicator="blue",
            alert=True,
        )




def _get_batch_stock(batch, warehouse):
    """Get available stock for a batch in a warehouse.

    Must go through ERPNext's own get_batch_qty, not a raw Stock Ledger Entry
    query: this site uses the Serial and Batch Bundle model (use_serial_batch_fields),
    where batch association lives in Serial and Batch Entry rows, and
    Stock Ledger Entry.batch_no is always NULL — a direct SLE.batch_no query
    silently returns 0 for every batch, however much stock is really there."""
    from erpnext.stock.doctype.batch.batch import get_batch_qty

    return flt(get_batch_qty(batch_no=batch, warehouse=warehouse))


@frappe.whitelist()
def get_available_tables(exclude_assignment=None):
    """Drying tables with room left, for quick assignment.

    A partly-loaded table is still usable, so this returns anything with free
    space — not just status == "Available", which hid every table that had so
    much as one debe on it and was why a table could never be reused.
    """
    tables = frappe.get_all(
        "Drying Table",
        filters={"status": ["!=", "Under Maintenance"]},
        fields=["name", "table_id", "status", "capacity_debes"],
        order_by="table_id asc",
    )
    out = []
    for t in tables:
        capacity = int(t.capacity_debes) if t.capacity_debes and int(t.capacity_debes) > 0 else DEFAULT_TABLE_CAPACITY_DEBES
        used = _debes_on_table(t.name, exclude_assignment=exclude_assignment)
        free = capacity - used
        if free <= 0:
            continue
        out.append({
            "name": t.name,
            "table_id": t.table_id,
            "status": t.status,
            "capacity_debes": capacity,
            "used_debes": int(used),
            "free_debes": int(free),
        })
    return out


@frappe.whitelist()
def get_tables_by_batch(batch):
    """Return all active drying assignments for a given batch."""
    assignments = frappe.db.sql(
        """
        SELECT da.name, da.start_date, da.drying_status, dte.drying_table, dte.coffee_type,
               dte.debes_quantity, dte.initial_weight_kg
        FROM `tabDrying Assignment` da
        JOIN `tabDrying Table Entry` dte ON dte.parent = da.name
        WHERE da.batch = %s AND da.docstatus < 2
        """,
        batch,
        as_dict=True,
    )
    return assignments
