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
              AND da.docstatus = 0
              AND IFNULL(dte.moved_to_bin, 0) = 0
              AND da.name != %(exclude)s
            """,
            {"table": drying_table, "exclude": exclude_assignment or ""},
        )[0][0]
    )


class DryingAssignment(Document):
    def validate(self):
        self._check_moved_tables()
        self._check_trip_locks()
        self._validate_tables()
        self._calculate_totals()
        self._derive_status()

    def _derive_status(self):
        """Status is not a human step: In Progress while the batch is a draft, Completed once it submits."""
        self.drying_status = "Completed" if self.docstatus == 1 else "In Progress"
        if self.docstatus == 1:
            self.completed_drying = 1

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

        if self.docstatus == 1:
            return  # a submitted batch is off the tables: its rows are history, not a placement

        for drying_table, rows in wanted.items():
            capacity = _table_capacity(drying_table)
            already_on_table = _debes_on_table(drying_table, exclude_assignment=self.name)
            adding = sum(flt(r.debes_quantity) for r in rows if not r.moved_to_bin)

            if adding and already_on_table + adding > capacity:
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

    def moved_tables(self):
        """Tables taken off whole by the old per-table move (trips are tracked per table and type)."""
        return {r.drying_table for r in self.get("early_removals") or []
            if r.stock_entry and r.drying_table and not is_trip(r)}

    def trip_pairs(self):
        """{(table, coffee type)} a take-off trip has emptied."""
        out = set()
        for r in self.get("early_removals") or []:
            if r.stock_entry and is_trip(r):
                out |= {(t.strip(), r.coffee_type) for t in (r.emptied_tables or "").split(",") if t.strip()}
        return out

    def _check_moved_tables(self):
        """A table already taken off to the bins keeps the rows it was moved
        with: its wet kg has left the tables in a posted stock entry."""
        # an amended copy (or a cancelled move) keeps no early rows: their
        # stock entry is no longer live, the coffee is back on the table
        live = [r for r in self.get("early_removals") or []
            if r.stock_entry and frappe.db.get_value("Stock Entry", r.stock_entry, "docstatus") == 1]
        if len(live) != len(self.get("early_removals") or []):
            self.set("early_removals", live)
        moved = {}
        for r in live:
            if is_trip(r):
                continue
            moved[r.drying_table] = flt(moved.get(r.drying_table, 0) + flt(r.wet_kg), 3)
        now = {}
        pairs = self.trip_pairs()
        for row in self.table_assignments:
            row.moved_to_bin = 1 if row.drying_table in moved or (row.drying_table, row.coffee_type) in pairs else 0
            if row.drying_table in moved:
                now[row.drying_table] = flt(now.get(row.drying_table, 0) + flt(row.initial_weight_kg), 3)
        for table, kg in moved.items():
            if abs(now.get(table, 0) - kg) > 0.01:
                frappe.throw(_("Drying Table {0} was already moved to the bins with {1} kg on it. "
                    "Undo that move (Coffee dashboard → Drying) before changing its rows.").format(table, kg))

    def _check_trip_locks(self):
        """With trips posted, the load entry is frozen: a table that came off keeps its rows, and a
        type's wet kg on the tables may not drop below what trips have already taken."""
        if self.is_new() or not any(r.stock_entry and is_trip(r) for r in self.get("early_removals") or []):
            return
        before = {r.name: r for r in frappe.get_all("Drying Table Entry", filters={"parent": self.name,
            "parenttype": "Drying Assignment"}, fields=["name", "drying_table", "coffee_type", "debes_quantity",
            "initial_weight_kg", "moved_to_bin"])}
        for r in self.table_assignments:
            old = before.get(r.name)
            if old and old.moved_to_bin and (old.drying_table, old.coffee_type, flt(old.debes_quantity)) != (
                    r.drying_table, r.coffee_type, flt(r.debes_quantity)):
                frappe.throw(_("{0} ({1}) already came off the tables in a trip: its row can no longer change. "
                    "Undo that trip first.").format(r.drying_table, r.coffee_type))
        taken = {}
        for r in self.get("early_removals") or []:
            if r.stock_entry and is_trip(r):
                taken[r.coffee_type] = flt(taken.get(r.coffee_type, 0) + flt(r.wet_kg), 3)
        loaded = {}
        for r in self.table_assignments:
            if r.coffee_type:
                loaded[r.coffee_type] = flt(loaded.get(r.coffee_type, 0) + flt(r.initial_weight_kg), 3)
        for ctype, kg in taken.items():
            if loaded.get(ctype, 0) + 0.001 < kg:
                frappe.throw(_("{0}: {1} kg wet is already off the tables in trips, so the rows cannot hold less than that.")
                    .format(ctype, kg))

    def _validate_completion(self):
        if not self.remaining_rows():
            return  # every table already went to the bins early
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

    def remaining_rows(self):
        moved = self.moved_tables()
        return [r for r in self.table_assignments if r.drying_table not in moved and flt(r.debes_quantity) > 0]

    def loaded_by_item(self, remaining=False):
        """{parchment item: wet kg} this assignment put on the tables (with
        remaining=True: still on them, leaving out tables moved early)."""
        out = {}
        moved = self.moved_tables() if remaining else set()
        for row in self.table_assignments:
            if row.drying_table in moved:
                continue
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
            moved = self.moved_tables()
            for r in self.table_removals or []:
                if r.drying_table in moved and flt(r.final_weight_kg) > 0:
                    frappe.throw(_("Per-Table Removal row {0}: {1} already went to the bins early.").format(
                        r.idx, r.drying_table))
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
        if self.load_stock_entry and (self.moved_tables() or self.get("early_removals")):
            if _targets(self.load_stock_entry) != want:
                frappe.throw(_("Some tables of this batch were already moved to the bins, so its loading "
                    "can no longer change. Undo those moves first."))
            return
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
        from upande_coffee.post_harvest import takeoff

        left = {t: v["tables_on"] for t, v in takeoff.still_on(self).items() if v["tables_on"]}
        if left:
            frappe.throw(_("Coffee is still on the tables: {0}. Take it off (Coffee dashboard → Drying) and the batch closes itself.")
                .format("; ".join(f"{t} on {', '.join(v)}" for t, v in left.items())))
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
        for r in reversed(self.get("early_removals") or []):
            _cancel_entry(r.stock_entry)
        if self.load_stock_entry:
            _cancel_entry(self.load_stock_entry)


def is_trip(row):
    """An early_removals row written by a take-off trip (not the old per-table move)."""
    return bool(row.get("emptied_tables")) or not row.get("drying_table")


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
    if any(r.stock_entry and is_trip(r) for r in doc.get("early_removals") or []):
        return  # every kg already left in a trip: nothing new to post
    settings = _settings()
    if not doc.tables_loaded:
        doc.sync_tables_stock()  # a draft from before loading existed

    taken = doc.loaded_by_item(remaining=True)
    to_bins = doc.removal_by_item_bin()
    if not taken and not to_bins and doc.moved_tables():
        # every table already went to the bins early: nothing left to move
        for drying_table in {r.drying_table for r in doc.table_assignments if r.drying_table}:
            _refresh_drying_table(drying_table)
        return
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
    for r in reversed(doc.get("early_removals") or []):
        _cancel_entry(r.stock_entry)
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
          AND da.docstatus = 0
          AND IFNULL(dte.moved_to_bin, 0) = 0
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


# ── early removal: one table -> bins while the batch is still drying ────


@frappe.whitelist(methods=["POST"])
def move_table_to_bin(assignment, drying_table, outputs, moisture_pct=None, posting_date=None):
    """Take one table of a batch that is still drying off to the bins now.

    outputs = [{"coffee_type", "final_weight_kg", "target_bin"}], one per type
    on the table. Posts a Repack: the table's wet kg (by type) out of the
    drying tables warehouse, the weighed dry kg into the bins. The table is
    freed for new coffee; the batch stays open and is completed as before for
    the tables still drying."""
    import json

    frappe.has_permission("Drying Assignment", "write", assignment, throw=True)
    doc = frappe.get_doc("Drying Assignment", assignment)
    if doc.docstatus != 0 or doc.drying_status == "Completed":
        frappe.throw(_("{0} is already completed: use its removal instead.").format(assignment))
    if drying_table in doc.moved_tables():
        frappe.throw(_("{0} already went to the bins.").format(drying_table))
    rows = [r for r in doc.table_assignments if r.drying_table == drying_table and flt(r.debes_quantity) > 0]
    if not rows:
        frappe.throw(_("{0} has no coffee from {1}.").format(drying_table, assignment))
    if not doc.load_stock_entry:
        doc.sync_tables_stock()
        doc.reload()
        rows = [r for r in doc.table_assignments if r.drying_table == drying_table and flt(r.debes_quantity) > 0]

    if isinstance(outputs, str):
        outputs = json.loads(outputs)
    wet = {}  # coffee type -> wet kg
    for r in rows:
        wet[r.coffee_type] = flt(wet.get(r.coffee_type, 0) + flt(r.initial_weight_kg), 3)
    dry = {}
    for o in outputs or []:
        kg, ctype, target = flt(o.get("final_weight_kg")), o.get("coffee_type"), o.get("target_bin")
        if kg <= 0:
            continue
        if ctype not in wet:
            frappe.throw(_("{0} has no {1} on it.").format(drying_table, ctype))
        if not target:
            frappe.throw(_("Choose the bin for the {0}.").format(ctype))
        dry[(ctype, target)] = flt(dry.get((ctype, target), 0) + kg, 3)
    missing = [t for t in wet if not any(k[0] == t for k in dry)]
    if missing:
        frappe.throw(_("Weigh the {0} off {1} too: the whole table goes at once.").format(", ".join(missing), drying_table))

    by_item_bin = {}
    for (ctype, target), kg in dry.items():
        key = (parchment.item_for_type(parchment.parchment_type_for(ctype)), target)
        by_item_bin[key] = flt(by_item_bin.get(key, 0) + kg, 3)
    bins.check_targets(by_item_bin)

    settings = _settings()
    day = posting_date or frappe.utils.today()
    se = _new_entry("Repack", day, f"Drying Assignment {doc.name}: table {drying_table} -> bins (early)",
        _company(settings), posting_time="14:00:00")
    for ctype, kg in wet.items():
        se.append("items", {
            "item_code": parchment.item_for_type(parchment.parchment_type_for(ctype)), "qty": kg, "uom": "Kilogram",
            "s_warehouse": settings.drying_tables_warehouse, "allow_zero_valuation_rate": 1,
        })
    for (item, target), kg in by_item_bin.items():
        se.append("items", _parchment_row(item, kg, t_warehouse=target))
    apply_coffee_defaults(se)
    se.insert(ignore_permissions=True)
    se.submit()

    for (ctype, target), kg in dry.items():
        doc.append("early_removals", {
            "drying_table": drying_table, "coffee_type": ctype, "wet_kg": wet[ctype],
            "final_weight_kg": kg, "target_bin": target, "moisture_pct": flt(moisture_pct) or None,
            "posting_date": day, "stock_entry": se.name,
        })
        wet[ctype] = 0  # wet kg counted once per type, on its first bin row
    for r in rows:
        r.moved_to_bin = 1
    doc.flags.ignore_permissions = True
    doc.save()
    _refresh_drying_table(drying_table)
    return {"stock_entry": se.name, "dry_kg": flt(sum(dry.values()), 2), "wet_kg": flt(sum(r.initial_weight_kg or 0 for r in rows), 2)}


@frappe.whitelist(methods=["POST"])
def undo_table_move(assignment, drying_table):
    """Put an early-moved table back: cancel its stock entry, the coffee is on the table again."""
    frappe.has_permission("Drying Assignment", "write", assignment, throw=True)
    doc = frappe.get_doc("Drying Assignment", assignment)
    if doc.docstatus != 0:
        frappe.throw(_("{0} is submitted: cancel it instead.").format(assignment))
    gone = [r for r in doc.get("early_removals") or [] if r.drying_table == drying_table]
    if not gone:
        frappe.throw(_("{0} was not moved early.").format(drying_table))
    for se in {r.stock_entry for r in gone if r.stock_entry}:
        _cancel_entry(se)
    doc.set("early_removals", [r for r in doc.early_removals if r.drying_table != drying_table])
    for r in doc.table_assignments:
        if r.drying_table == drying_table:
            r.moved_to_bin = 0
    doc.flags.ignore_permissions = True
    doc.save()
    _refresh_drying_table(drying_table)
    return {"ok": 1}


@frappe.whitelist()
def table_contents(drying_table):
    """What is on a table now, per open assignment and type, for the move-to-bin form."""
    rows = frappe.db.sql(
        """SELECT da.name AS assignment, da.batch, da.start_date, dte.coffee_type,
            SUM(dte.debes_quantity) AS debes, SUM(dte.initial_weight_kg) AS wet_kg
        FROM `tabDrying Table Entry` dte JOIN `tabDrying Assignment` da ON da.name = dte.parent
        WHERE dte.drying_table = %s AND dte.parenttype = 'Drying Assignment' AND da.docstatus = 0
          AND IFNULL(dte.moved_to_bin, 0) = 0 AND dte.debes_quantity > 0
        GROUP BY da.name, da.batch, da.start_date, dte.coffee_type ORDER BY da.start_date, da.name""",
        drying_table, as_dict=True)
    out = {}
    for r in rows:
        a = out.setdefault(r.assignment, {"assignment": r.assignment, "batch": r.batch, "start_date": r.start_date, "types": []})
        a["types"].append({"coffee_type": r.coffee_type, "debes": flt(r.debes), "wet_kg": flt(r.wet_kg, 2),
            "parchment_type": parchment.parchment_type_for(r.coffee_type)})
    moved = frappe.db.sql(
        """SELECT er.parent AS assignment, er.coffee_type, er.final_weight_kg, er.target_bin, er.posting_date, er.stock_entry
        FROM `tabDrying Early Removal` er JOIN `tabDrying Assignment` da ON da.name = er.parent
        WHERE er.drying_table = %s AND da.docstatus = 0 ORDER BY er.posting_date DESC""", drying_table, as_dict=True)
    return {"table": drying_table, "assignments": list(out.values()), "moved": moved,
        "bins": [dict(b, held_kg=flt(sum(bins.held_kg(b.warehouse).values()), 1)) for b in bins.bin_rows()]
            or [{"warehouse": w, "parchment_type": None, "capacity_kg": 0, "held_kg": None} for w in parchment.bin_warehouses()]}
