import frappe
from frappe.utils import flt
from frappe import _
from frappe.model.document import Document

from upande_coffee.stock import apply_coffee_defaults


def _settings():
    s = frappe.get_cached_doc("Coffee Settings")
    if not (s.parchment_item and s.dry_mill_warehouse and s.milled_store_warehouse):
        frappe.throw(
            _("Set Parchment Item, Dry Mill Warehouse and Milled Store Warehouse in Coffee Settings.")
        )
    return s


def _bag_kg():
    return frappe.get_cached_doc("Coffee Settings").bag_weight_kg or 60


def _booking_exists():
    """The Booking doctype has been retired in favour of Sales Order. Many
    legacy code paths in this file still reference it — they're only
    executed if the doctype is still present in the DB (transitional
    installs). Sites on the current version return False here and the
    Booking-related work is silently skipped."""
    try:
        return bool(frappe.db.exists("DocType", "Booking"))
    except Exception:
        return False


# ── Helpers previously in booking.py — inlined here so the file survives the
#    Booking doctype removal. Same semantics.
def parchment_item_for(parchment_type=None):
    """Item a parchment type is stored as (kept for callers in other modules)."""
    from upande_coffee import parchment

    return parchment.item_for(parchment_type)


def _source_orders(doc):
    if doc.outturn_type == "Super Outturn":
        return [r.sales_order for r in (doc.component_bookings or []) if r.get("sales_order")]
    return [doc.custom_source_sales_order] if doc.get("custom_source_sales_order") else []


def parchment_in(doc):
    """{parchment item: kg} this outturn mills, by type.

    What actually arrived on the order's submitted Coffee Intakes; else what
    the order expects (its parchment types); else the default parchment item.
    Scaled to the outturn's parchment weight when that was typed differently,
    so the kilos consumed always equal the parchment weight on the statement."""
    from upande_coffee import parchment

    got = {}
    for so in _source_orders(doc):
        rows = frappe.db.sql(
            """SELECT i.parchment_type, SUM(CASE WHEN i.net_kg > 0 THEN i.net_kg ELSE i.qty_kg END) AS kg FROM `tabCoffee Intake Item` i
            JOIN `tabCoffee Intake` c ON c.name = i.parent
            WHERE c.sales_order = %s AND c.docstatus = 1 GROUP BY i.parchment_type""",
            so, as_dict=True,
        )
        if not rows:
            rows = frappe.get_all(
                "Endebess Parchment Type",
                filters={"parent": so, "parenttype": "Sales Order"},
                fields=["parchment_type", "expected_weight_kg as kg"],
            )
        for r in rows:
            if flt(r.kg) > 0:
                item = parchment.item_for(r.parchment_type)
                got[item] = got.get(item, 0) + flt(r.kg)
    total = sum(got.values())
    want = flt(doc.parchment_weight) or flt(doc.output_weight)
    if not got:
        return {parchment.item_for(None): want}
    if want and abs(total - want) > 0.01:
        got = {item: kg * want / total for item, kg in got.items()}
    return {item: flt(kg, 3) for item, kg in got.items()}


def _received_kg(doc):
    orders = _source_orders(doc)
    if not orders:
        return 0
    return flt(frappe.db.sql(
        """SELECT COALESCE(SUM(CASE WHEN i.net_kg > 0 THEN i.net_kg ELSE i.qty_kg END), 0) FROM `tabCoffee Intake Item` i
        JOIN `tabCoffee Intake` c ON c.name = i.parent
        WHERE c.sales_order IN %s AND c.docstatus = 1""",
        (tuple(orders),),
    )[0][0])


def _weight_problem(parchment_kg, received, milled):
    """Why the parchment milled can't be right for this booking, else None.

    It must be what is left of what arrived on the booking's Coffee Intakes
    (within half a kilo): more can't have been milled, and less leaves parchment
    in the dry mill that was in fact milled. The usual cause of less is the
    booked weight typed in place of the received one (09EM0006: 2,040 booked,
    2,270 received). Not checked until something has been received."""
    parchment_kg, received, milled = flt(parchment_kg), flt(received), flt(milled)
    if not received:
        return None
    left = received - milled
    if parchment_kg > left + 0.5:
        return _("Parchment milled ({0} kg) is more than arrived for this booking: {1} kg received on Coffee Intakes, {2} kg already milled, {3} kg left.").format(
            parchment_kg, received, milled, left)
    if parchment_kg < left - 0.5:
        return _("Parchment milled ({0} kg) is less than arrived for this booking: {1} kg received on Coffee Intakes, {2} kg already milled, {3} kg left. "
            "Enter the received weight, not the booked weight; the empty bags go in Empty Bags Weight.").format(
            parchment_kg, received, milled, left)
    return None


def _allocate_batches(item_code, warehouse, required_qty, prefer_batch=None):
    """FIFO batch allocation for a batched item in one warehouse, optionally
    consuming prefer_batch first. Returns [(batch_no, qty)] covering
    required_qty; for non-batched items a single unbatched row."""
    if not frappe.db.get_value("Item", item_code, "has_batch_no"):
        return [(None, flt(required_qty))]

    rows = frappe.db.sql(
        """SELECT COALESCE(sbe.batch_no, sle.batch_no) AS batch_no,
                SUM(COALESCE(sbe.qty, sle.actual_qty)) AS qty, MIN(sle.posting_date) first_seen
        FROM `tabStock Ledger Entry` sle
        LEFT JOIN `tabSerial and Batch Entry` sbe ON sbe.parent = sle.serial_and_batch_bundle
        WHERE sle.warehouse = %s AND sle.item_code = %s AND sle.is_cancelled = 0
        GROUP BY COALESCE(sbe.batch_no, sle.batch_no)
        HAVING batch_no IS NOT NULL AND qty > 0
        ORDER BY first_seen, batch_no""",
        (warehouse, item_code),
        as_dict=True,
    )
    if prefer_batch:
        rows.sort(key=lambda r: 0 if r.batch_no == prefer_batch else 1)
    remaining = flt(required_qty)
    alloc = []
    for r in rows:
        if remaining <= 0:
            break
        take = min(flt(r.qty), remaining)
        alloc.append((r.batch_no, take))
        remaining -= take
    if remaining > 0.01:
        frappe.throw(
            _("Insufficient batched stock of {0} in {1}: need {2} kg, found {3} kg.").format(
                item_code, warehouse, flt(required_qty), flt(required_qty) - remaining
            )
        )
    return alloc

# Map grade codes to item codes
GRADE_ITEM_MAP = {
    "AA": "AA",
    "AB": "AB",
    "PB": "PB",
    "C": "C",
    "TT": "TT",
    "T": "T",
    "HE": "HE",
    "E": "E",
    "NH": "NH",
    "NL": "NL",
    "ML": "ML",
    "MH": "MH",
    "SB": "SB",
    "UG1": "UG1",
    "UG2": "UG2",
    "UG3": "UG3",
}


class OutturnStatement(Document):
    def autoname(self):
        """Normal outturns are named by their outturn number (booking name),
        e.g. 16EM0001 — batches then read 16EM0001-AA. Super Outturns keep
        the naming series."""
        if self.outturn_type != "Super Outturn" and self.outturn_number:
            if frappe.db.exists("Outturn Statement", self.outturn_number):
                frappe.throw(
                    _("An Outturn Statement named {0} already exists.").format(self.outturn_number)
                )
            self.name = self.outturn_number

    def validate(self):
        self._fetch_parchment_weight()
        self._calculate_grade_weights()
        self._calculate_milling_loss()
        self._map_grade_items()

    def _fetch_parchment_weight(self):
        # What arrived on submitted Coffee Intakes beats the order's estimate.
        if not flt(self.parchment_weight):
            received = _received_kg(self)
            if received:
                self.parchment_weight = received
        # SO-based auto-fill (current flow):
        #   Super Outturn → sum row.parchment_weight across component rows;
        #                   grower is the join of all component customers.
        #   Normal        → parchment_weight sums the SO's parchment types;
        #                   grower = SO.customer.
        # Legacy Booking fallback runs only if the Booking doctype is still
        # present in the DB (transitional installs).
        if self.outturn_type == "Super Outturn":
            total = 0
            growers = []
            for row in (self.component_bookings or []):
                # Prefer the new Sales Order link; fall back to legacy row.grower.
                if row.get("sales_order"):
                    if not row.get("parchment_weight"):
                        # Derive parchment weight from the SO's parchment types.
                        types = frappe.get_all(
                            "Endebess Parchment Type",
                            filters={"parent": row.sales_order, "parenttype": "Sales Order"},
                            fields=["expected_weight_kg"],
                        )
                        row.parchment_weight = sum(flt(t.expected_weight_kg) for t in types)
                    if not row.get("grower"):
                        row.grower = frappe.db.get_value("Sales Order", row.sales_order, "customer")
                total += flt(row.get("parchment_weight"))
                if row.get("grower") and row.grower not in growers:
                    growers.append(row.grower)

            # Legacy Booking hydration for any pre-existing rows without SO.
            if _booking_exists():
                for row in (self.component_bookings or []):
                    if row.get("sales_order") or not row.get("booking_outturn"):
                        continue
                    booking = frappe.get_value(
                        "Booking", row.booking_outturn, ["net_weight", "grower"], as_dict=True
                    )
                    if booking:
                        total += booking.net_weight or 0
                        if booking.grower and booking.grower not in growers:
                            growers.append(booking.grower)

            self.parchment_weight = total
            self.grower = ", ".join(growers) if growers else self.grower
            return

        # Normal outturn — SO-based path first.
        if self.get("custom_source_sales_order"):
            so = frappe.db.get_value(
                "Sales Order", self.custom_source_sales_order,
                ["customer", "custom_outturn_number"], as_dict=True,
            )
            if so:
                if not self.outturn_number:
                    self.outturn_number = so.custom_outturn_number
                if not self.grower:
                    self.grower = so.customer
                if not self.parchment_weight:
                    types = frappe.get_all(
                        "Endebess Parchment Type",
                        filters={"parent": self.custom_source_sales_order, "parenttype": "Sales Order"},
                        fields=["expected_weight_kg"],
                    )
                    self.parchment_weight = sum(flt(t.expected_weight_kg) for t in types)
                return

        # Legacy Booking fallback for Normal outturns.
        if _booking_exists() and self.outturn_number:
            booking = frappe.get_value(
                "Booking", self.outturn_number, ["net_weight", "grower"], as_dict=True
            )
            if booking:
                self.parchment_weight = booking.net_weight or 0
                self.grower = booking.grower or self.grower

    def _calculate_grade_weights(self):
        bag_kg = _bag_kg()
        total = 0
        for row in self.table_cyvh:
            row.net_weight = (row.no_of_bags or 0) * bag_kg + (row.no_of_pockets or 0)
            total += row.net_weight
        # Output Weight is derived from the grade breakdown, not typed
        # separately -- before_submit already treats the grade total as the
        # ground truth (it throws if output_weight drifts from this same sum),
        # so there was never a second, independent source for this number.
        self.output_weight = total

    def _calculate_milling_loss(self):
        # Received Weight (parchment_weight) - Empty Bags Weight (bag_weight) = Input Weight
        # (initial_weight); milling loss is measured on the Input Weight.
        received_wt = flt(self.parchment_weight)
        if received_wt > 0 and self.meta.has_field("initial_weight"):
            self.initial_weight = flt(received_wt - flt(self.get("bag_weight")), 3)
        input_wt = flt(self.get("initial_weight")) or received_wt
        if input_wt > 0 and self.output_weight is not None:
            self.milling_loss = flt((input_wt - flt(self.output_weight)) / input_wt * 100, 3)
        # outturn % on the same Input Weight, so outturn % + milling loss % = 100
        self.outturn_pct = flt(flt(self.output_weight) / input_wt * 100, 2) if input_wt > 0 else 0

    def _map_grade_items(self):
        # `grade` is now a direct Link → Item, so item_code equals grade.
        # GRADE_ITEM_MAP is still consulted as a fallback for any legacy
        # rows whose grade was persisted as a bare code (AA / AB / …)
        # before the Select → Link migration.
        for row in self.table_cyvh:
            row.item_code = GRADE_ITEM_MAP.get(row.grade, row.grade)

    def _check_weights(self):
        """Parchment milled is what is charged per tonne and what is used up
        from the dry mill: it must be there and can't exceed what arrived."""
        if flt(self.parchment_weight) <= 0:
            frappe.throw(_("Enter the parchment weight milled (kg). It is charged per tonne and used up from the dry mill."))
        orders = _source_orders(self)
        for so in orders:
            if frappe.db.get_value("Sales Order", so, "docstatus") != 1:
                frappe.throw(_("Booking {0} is still a draft. Submit it before milling its coffee.").format(so))
        received = _received_kg(self)
        if received:
            milled = flt(frappe.db.sql(
                """SELECT COALESCE(SUM(os.parchment_weight), 0) FROM `tabOutturn Statement` os
                WHERE os.docstatus = 1 AND os.name != %s AND os.custom_source_sales_order IN %s""",
                (self.name, tuple(orders)),
            )[0][0]) if self.outturn_type != "Super Outturn" else 0
            problem = _weight_problem(self.parchment_weight, received, milled)
            if problem:
                frappe.throw(problem)

    def before_submit(self):
        self._check_weights()
        if self.outturn_type == "Super Outturn":
            if not self.component_bookings:
                frappe.throw(_("At least one Component Booking is required for a Super Outturn."))
            # Check no booking is already used in another submitted outturn
            for row in self.component_bookings:
                existing = frappe.db.sql(
                    """
                    SELECT os.name FROM `tabOutturn Statement` os
                    JOIN `tabOutturn Component` oc ON oc.parent = os.name
                    WHERE oc.booking_outturn = %s AND os.docstatus = 1 AND os.name != %s
                    """,
                    (row.booking_outturn, self.name),
                )
                if existing:
                    frappe.throw(
                        _("Booking {0} is already in a submitted Outturn Statement ({1}).").format(
                            row.booking_outturn, existing[0][0]
                        )
                    )
        else:
            if not self.outturn_number:
                frappe.throw(_("Booking (Outturn Number) is required for a Normal outturn."))
            # Check this booking is not already in another submitted outturn
            existing = frappe.db.get_value(
                "Outturn Statement",
                {"outturn_number": self.outturn_number, "docstatus": 1, "name": ("!=", self.name)},
                "name",
            )
            if existing:
                frappe.throw(
                    _("Booking {0} is already used in Outturn Statement {1}.").format(
                        self.outturn_number, existing
                    )
                )

        if not self.table_cyvh:
            frappe.throw(_("At least one grade row is required in the Outturn Details."))
        bag_kg = _bag_kg()
        total_grade_weight = sum(
            (row.no_of_bags or 0) * bag_kg + (row.no_of_pockets or 0) for row in self.table_cyvh
        )
        if abs(total_grade_weight - self.output_weight) > 1:
            frappe.throw(
                _("Grade breakdown total ({0} kg) does not match output weight ({1} kg). Please reconcile.").format(
                    total_grade_weight, self.output_weight
                )
            )

        # milling cannot create coffee: output can never exceed the parchment in
        if self.parchment_weight and self.output_weight > self.parchment_weight:
            frappe.throw(
                _("Output ({0} kg) cannot exceed the parchment that went in ({1} kg).").format(
                    self.output_weight, self.parchment_weight
                )
            )

    def on_submit(self):
        pass  # handled by doc_events


def on_submit_create_milled_stock(doc, method):
    """Create Repack Stock Entry: Parchment -> Graded Coffee items.
    Consumes the INPUT parchment weight (milling loss is inherent: output
    weighs less); prefers the outturn's own batch, then FIFO."""
    settings = _settings()
    from upande_coffee.ownership import clean_store_for

    clean_store = clean_store_for(doc)  # the outgrower clean store for growers' outturns
    consume = parchment_in(doc)
    for item, kg in consume.items():
        available = flt(_get_warehouse_stock(item, settings.dry_mill_warehouse))
        if available + 0.001 < kg:
            frappe.throw(
                _("Insufficient {0} in {1}. Available: {2} kg, Required: {3} kg.").format(
                    item, settings.dry_mill_warehouse, available, kg
                )
            )

    se = frappe.new_doc("Stock Entry")
    se.stock_entry_type = "Repack"
    se.posting_date = frappe.utils.today()
    se.company = frappe.db.get_value("Warehouse", settings.dry_mill_warehouse, "company")
    # Use doc.name as the unique reference in remarks so cancel can find it reliably
    se.remarks = f"Milling output for {doc.name}"

    # Source: each parchment type from the dry mill — own outturn batch
    # first, then FIFO (parchment items are not batched on Kaitet)
    consumed_value = 0
    for item, kg in consume.items():
        for batch_no, qty in _allocate_batches(
            item, settings.dry_mill_warehouse, kg, prefer_batch=doc.outturn_number
        ):
            se.append(
                "items",
                {
                    "item_code": item,
                    "qty": qty,
                    "uom": "Kilogram",
                    "s_warehouse": settings.dry_mill_warehouse,
                    "batch_no": batch_no,
                    "use_serial_batch_fields": 1,
                    "allow_zero_valuation_rate": 1,
                },
            )
        consumed_value += kg * flt(frappe.db.get_value(
            "Bin", {"warehouse": settings.dry_mill_warehouse, "item_code": item}, "valuation_rate"))

    # Finished goods: each grade goes to milled store
    # multiple finished goods in a Repack need manual rates (ERPNext v16):
    # spread the consumed parchment value uniformly per output kg
    out_rate = (consumed_value / doc.output_weight) if doc.output_weight else 0

    bag_kg = _bag_kg()
    for row in doc.table_cyvh:
        weight = (row.no_of_bags or 0) * bag_kg + (row.no_of_pockets or 0)
        if weight > 0:
            item_code = GRADE_ITEM_MAP.get(row.grade, row.grade)
            if not frappe.db.exists("Item", item_code):
                frappe.throw(
                    _("Item {0} (for grade {1}) does not exist. Please create it first.").format(
                        item_code, row.grade
                    )
                )
            # Batch uses doc.name so Endebess can dispatch by outturn+grade.
            # Only for batched grade items: Kaitet's are not batched, and a
            # batch_no on a non-batched item fails the Stock Entry.
            batched = frappe.db.get_value("Item", item_code, "has_batch_no")
            batch_id = f"{doc.name}-{row.grade}" if batched else None
            if batched and not frappe.db.exists("Batch", batch_id):
                b = frappe.new_doc("Batch")
                b.batch_id = batch_id
                b.item = item_code
                b.insert(ignore_permissions=True)

            se.append(
                "items",
                {
                    "item_code": item_code,
                    "qty": weight,
                    "uom": "Kilogram",
                    "t_warehouse": clean_store,
                    "is_finished_item": 1,
                    "set_basic_rate_manually": 1,
                    "basic_rate": out_rate,
                    "batch_no": batch_id,
                    "use_serial_batch_fields": 1,
                    "allow_zero_valuation_rate": 1,
                },
            )

    # Milling is costed to the mill: Coffee Settings → Milling Cost Centre /
    # Milling Cost Account (Kaitet: Mill - KL, 50101205 - Milling Costs - KL).
    for row in se.items:
        row.cost_center = settings.get("milling_cost_center") or row.get("cost_center")
        row.expense_account = settings.get("milling_expense_account") or row.get("expense_account")
    apply_coffee_defaults(se)
    se.insert(ignore_permissions=True)
    se.submit()

    # Update legacy Booking status (skip entirely if Booking is gone).
    if _booking_exists():
        if doc.outturn_type == "Super Outturn":
            for row in (doc.component_bookings or []):
                if frappe.db.exists("Booking", row.booking_outturn):
                    frappe.db.set_value(
                        "Booking", row.booking_outturn, "status", "Completed", update_modified=False
                    )
        elif doc.outturn_number and frappe.db.exists("Booking", doc.outturn_number):
            frappe.db.set_value(
                "Booking", doc.outturn_number, "status", "Completed", update_modified=False
            )

    frappe.msgprint(
        _("Milled stock entry {0} created. {1} kg graded coffee moved to {2}.").format(
            se.name, doc.output_weight, clean_store
        ),
        indicator="green",
        title=_("Milling Complete"),
    )


def before_cancel_check_holds(doc, method):
    """An outturn's lots cannot be taken out of the estate store while a contract holds them."""
    from upande_coffee.api.contractapi import held_lots_message

    batches = {f"{doc.name}-{g}" for row in (doc.table_cyvh or []) if row.grade
        for g in (row.grade, GRADE_ITEM_MAP.get(row.grade, row.grade))}
    msg = held_lots_message(sorted(batches))
    if msg:
        frappe.throw(_("Cannot cancel {0}. {1}. Release the lots first.").format(doc.name, msg))


def on_cancel_reverse_milled_stock(doc, method):
    """On cancel: find and cancel the linked milling stock entry."""
    # Try new-style remarks first (uses doc.name)
    se_name = frappe.db.get_value(
        "Stock Entry",
        {"remarks": f"Milling output for {doc.name}", "docstatus": 1},
        "name",
    )
    if not se_name:
        # Fallback for records created before the naming_series change
        se_name = frappe.db.get_value(
            "Stock Entry",
            {
                "remarks": f"Milling output for outturn {doc.outturn_number} - {doc.grower}",
                "docstatus": 1,
            },
            "name",
        )
    if se_name:
        se = frappe.get_doc("Stock Entry", se_name)
        se.cancel()

    # Reset legacy Booking statuses (skip if Booking is gone).
    if _booking_exists():
        if doc.outturn_type == "Super Outturn":
            for row in (doc.component_bookings or []):
                if frappe.db.exists("Booking", row.booking_outturn):
                    frappe.db.set_value(
                        "Booking", row.booking_outturn, "status", "Transferred", update_modified=False
                    )
        elif doc.outturn_number and frappe.db.exists("Booking", doc.outturn_number):
            frappe.db.set_value(
                "Booking", doc.outturn_number, "status", "Transferred", update_modified=False
            )


@frappe.whitelist()
def create_delivery_note(outturn_name):
    """Draft Delivery Note billing an EXTERNAL grower for what actually
    happened. Same maths as the old Milling Invoice print format:

      Milling     = parchment milled (outturn parchment weight) / 1000      -> tonnes
      Handling    = parchment received (submitted Coffee Intakes) / bag kg  -> bags
      Export bags = grade bags + 1 per grade with pockets, issued from the
                    bag store, VAT 16% on that line only
      Transport   = output weight / bag kg, when the Sales Order (or the
                    outturn) asks for transport

    Rates: the grower's Sales Order line when it has one, else the Coffee
    Settings price list (Endebess Milling Charges USD on Kaitet). A Delivery
    Note rather than an invoice so the jute bags leave the store; the Sales
    Invoice is made from the DN. Estate (internal) outturns are not charged."""
    doc = frappe.get_doc("Outturn Statement", outturn_name)
    if doc.docstatus != 1:
        frappe.throw(_("Submit the Outturn Statement before creating its Delivery Note."))
    if doc.linked_delivery_note and frappe.db.get_value(
        "Delivery Note", doc.linked_delivery_note, "docstatus"
    ) in (0, 1):
        frappe.throw(_("Delivery Note {0} already exists for this outturn.").format(doc.linked_delivery_note))
    if not doc.get("custom_source_sales_order"):
        frappe.throw(_("Set the Source Sales Order on this outturn first - the charges come from it."))

    so = frappe.get_doc("Sales Order", doc.custom_source_sales_order)
    if frappe.db.get_value("Customer", so.customer, "is_internal_customer"):
        frappe.throw(_("{0} is an internal customer - estate coffee is not charged for milling.").format(so.customer))

    settings = frappe.get_cached_doc("Coffee Settings")
    bag_kg = flt(settings.bag_weight_kg) or 60
    arrived = flt(frappe.db.sql(
        """SELECT COALESCE(SUM(CASE WHEN i.net_kg > 0 THEN i.net_kg ELSE i.qty_kg END), 0) FROM `tabCoffee Intake Item` i
        JOIN `tabCoffee Intake` c ON c.name = i.parent
        WHERE c.sales_order = %s AND c.docstatus = 1""",
        so.name,
    )[0][0])
    arrived_from = "received on Coffee Intake"
    milled, output = flt(doc.parchment_weight), flt(doc.output_weight)
    if not arrived:
        arrived, arrived_from = milled, "no submitted Coffee Intake, so the outturn parchment weight"
    export_bags = sum((g.no_of_bags or 0) + (1 if (g.no_of_pockets or 0) > 0 else 0) for g in doc.table_cyvh)
    bag_item = frappe.db.get_value("Item", {"item_name": "Coffee Jute Bags", "disabled": 0}, "name")
    vat_template, vat_account = _vat_16(so.company)

    # (item, keyword to find it on the SO, qty, description, warehouse, item tax template)
    specs = [
        (settings.endebess_milling_item, "milling", milled / 1000, f"Milling - {milled} kg parchment milled", None, None),
        (settings.endebess_handling_item, "handling", arrived / bag_kg,
            f"Handling - {arrived} kg {arrived_from} / {bag_kg} kg bags", None, None),
    ]
    if bag_item and export_bags:
        specs.append((bag_item, "bag", export_bags,
            f"Export bags - {export_bags} (grade bags + 1 per grade with pockets), VAT 16%",
            _fullest_bin(bag_item, so.company), vat_template))
    if so.get("custom_transport_expenses") or doc.get("transport_expenses"):
        specs.append((settings.endebess_transport_item, "transport", output / bag_kg,
            f"Transport - {output} kg clean / {bag_kg} kg bags", None, None))

    dn = frappe.new_doc("Delivery Note")
    dn.update({
        "customer": so.customer, "company": so.company, "currency": so.currency,
        "conversion_rate": so.conversion_rate or 1,
        "selling_price_list": settings.endebess_price_list or so.selling_price_list,
        "posting_date": frappe.utils.nowdate(),
        "instructions": f"Milling charges for outturn {doc.outturn_number or doc.name} ({so.name}): "
            f"{arrived} kg received, {milled} kg milled, {output} kg clean.",
    })
    # same rate both ways, or a USD note bills 45.10 for a 45.00 charge
    dn.price_list_currency = frappe.db.get_value("Price List", dn.selling_price_list, "currency")
    if dn.price_list_currency == dn.currency:
        dn.plc_conversion_rate = dn.conversion_rate

    for code, word, qty, description, warehouse, tax_template in specs:
        line = None if word == "bag" else _so_line(so, code, word)
        code = line.item_code if line else code
        if not code:
            continue
        row = {"item_code": code, "qty": flt(qty, 3), "description": description,
            "warehouse": warehouse, "item_tax_template": tax_template}
        if line and flt(line.rate) > 0:
            row.update(rate=flt(line.rate), uom=line.uom)
        if line and so.docstatus == 1 and flt(qty, 3) <= flt(line.qty) - flt(line.delivered_qty) + 0.001:
            # tie the charge to the booking, so the order shows delivered / billed
            row.update(against_sales_order=so.name, so_detail=line.name)
        dn.append("items", row)
    if vat_account and bag_item and export_bags:
        dn.append("taxes", {"charge_type": "On Net Total", "account_head": vat_account, "rate": 0,
            "included_in_print_rate": 0, "description": "VAT 16% (export bags)"})
    if not dn.items:
        frappe.throw(_("No charge items - set the Milling / Handling service items in Coffee Settings."))
    dn.insert()
    frappe.db.set_value("Outturn Statement", doc.name, "linked_delivery_note", dn.name, update_modified=False)
    return dn.name


@frappe.whitelist()
def create_dispatch_note(outturn_name):
    """Draft Delivery Note sending an outgrower's clean coffee back to them:
    every grade the outturn still holds, from the store it sits in (the
    outgrower clean store once set), by outturn batch, at no charge (it is
    their coffee; the milling is billed on the charges note). Estate outturns
    leave on the buyer's own Sales Order instead."""
    from upande_coffee.api.deliverynoteapi import get_outturn_items
    from upande_coffee.ownership import is_outgrower_outturn, store_for

    doc = frappe.get_doc("Outturn Statement", outturn_name)
    if doc.docstatus != 1:
        frappe.throw(_("Submit the Outturn Statement before dispatching its coffee."))
    if not is_outgrower_outturn(doc):
        frappe.throw(_("{0} is not an outgrower's outturn. Estate coffee leaves on the buyer's Sales Order "
            "(Allocate to Buyer on the dashboard).").format(doc.name))
    open_dn = frappe.db.sql("""select distinct d.name from `tabDelivery Note` d join `tabDelivery Note Item` i
        on i.parent = d.name where d.docstatus = 0 and i.custom_outturn_number in %s""",
        ((doc.name, doc.outturn_number or doc.name),))
    if open_dn:
        frappe.throw(_("Draft Delivery Note {0} already dispatches this outturn. Submit or delete it first.").format(open_dn[0][0]))
    so = frappe.get_doc("Sales Order", _source_orders(doc)[0])
    bag_kg = _bag_kg()
    dn = frappe.new_doc("Delivery Note")
    dn.update({"customer": so.customer, "company": so.company, "posting_date": frappe.utils.nowdate(),
        "instructions": f"Clean coffee of outturn {doc.outturn_number or doc.name} returned to {so.customer}.",
        # the grower's own currency: a USD grower's ledger takes no KES note, even at rate 0
        "currency": so.currency, "conversion_rate": so.conversion_rate or 1,
        "selling_price_list": so.selling_price_list})
    dn.price_list_currency = frappe.db.get_value("Price List", dn.selling_price_list, "currency")
    if dn.price_list_currency == dn.currency:
        dn.plc_conversion_rate = dn.conversion_rate
    elif so.price_list_currency == dn.price_list_currency:
        dn.plc_conversion_rate = so.plc_conversion_rate
    for f in ("business_unit", "custom_business_unit", "custom_farm"):
        if so.get(f) and dn.meta.has_field(f):
            dn.set(f, so.get(f))
    from erpnext.stock.doctype.batch.batch import get_batch_qty

    short = []
    for g in get_outturn_items(doc.name, "Delivery Note"):
        owed = flt(g["remaining_kg"])
        if owed <= 0:
            continue
        wh = store_for(g["batch_id"], doc.name)
        # only what the store really holds can leave; say what is missing
        held = flt(get_batch_qty(batch_no=g["batch_id"], warehouse=wh)) if g["batch_id"] else flt(
            frappe.db.get_value("Bin", {"item_code": g["base_item_code"], "warehouse": wh}, "actual_qty"))
        kg = min(owed, held)
        if owed - kg > 0.5:
            short.append(f"{g['grade']}: {flt(owed - kg, 1)} kg")
        if kg <= 0:
            continue
        dn.append("items", {
            "item_code": g["base_item_code"], "qty": kg, "uom": "Kilogram", "rate": 0,
            "custom_outturn_number": doc.name, "custom_no_of_bags": int(kg // bag_kg),
            "custom_no_of_pockets": flt(kg % bag_kg, 2), "batch_no": g["batch_id"],
            "use_serial_batch_fields": 1 if g["batch_id"] else 0,
            "warehouse": wh, "allow_zero_valuation_rate": 1,
            "description": f"{g['grade']} - outturn {doc.outturn_number or doc.name}",
        })
    if not dn.items:
        frappe.throw(_("Nothing left to dispatch on outturn {0}.{1}").format(doc.name,
            (" " + _("Not in the store: {0}.").format(", ".join(short))) if short else ""))
    if short:
        dn.instructions += " Not in the store, left off: " + ", ".join(short) + "."
        frappe.msgprint(_("Left off, not in the store: {0}. Check the clean store count.").format(", ".join(short)),
            indicator="orange")
    dn.insert()
    return dn.name


def _so_line(so, code, word):
    """The Sales Order's charge line for this service: same item, else one whose
    name mentions it (older orders used other item codes for the same charge)."""
    return next((i for i in so.items if i.item_code == code), None) or next(
        (i for i in so.items if word in f"{i.item_name} {i.item_code}".lower()), None)


def _fullest_bin(item_code, company):
    rows = frappe.db.sql(
        """SELECT b.warehouse FROM `tabBin` b JOIN `tabWarehouse` w ON w.name = b.warehouse
        WHERE b.item_code = %s AND b.actual_qty > 0 AND w.company = %s
        ORDER BY b.actual_qty DESC LIMIT 1""",
        (item_code, company),
    )
    return rows[0][0] if rows else None


def _vat_16(company):
    """The company's active 16% Item Tax Template and its account. Only the bag
    line carries it, so the On Net Total row at 0% taxes nothing else."""
    rows = frappe.db.sql(
        """SELECT d.parent, d.tax_type FROM `tabItem Tax Template Detail` d
        JOIN `tabItem Tax Template` t ON t.name = d.parent
        WHERE t.company = %s AND d.tax_rate = 16 AND t.disabled = 0 LIMIT 1""",
        company,
    )
    return (rows[0][0], rows[0][1]) if rows else (None, None)


def _get_warehouse_stock(item_code, warehouse):
    result = frappe.db.sql(
        """
        SELECT SUM(actual_qty)
        FROM `tabStock Ledger Entry`
        WHERE item_code = %s AND warehouse = %s AND is_cancelled = 0
        """,
        (item_code, warehouse),
    )
    return result[0][0] or 0 if result else 0
