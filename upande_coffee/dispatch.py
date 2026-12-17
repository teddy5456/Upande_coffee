# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Coffee dispatch notes: the truck that carries clean coffee out of the mill.

A coffee dispatch note is a Delivery Note with a stock row tied to an outturn
(custom_outturn_number): the grower's coffee going back to them, or estate coffee
going to a buyer. Charges notes (milling, handling, transport) have no stock rows
and are left alone, and so are returns and every other business unit's notes.

- Before submit: vehicle, driver and movement permit are required. A blank vehicle
  or driver is first filled from the weighbridge ticket the truck was weighed on.
- Form layout: Vehicle No and Driver Name sit on the main tab under the permit and
  destination, not in More Info → Transporter Info (ensure_truck_fields_up_front).
"""

import json

import frappe
from frappe import _

TRUCK_FIELDS = ("vehicle_no", "driver_name")
# Vehicle No and Driver Name go right after this field on the Delivery Note's main tab
TRUCK_AFTER = "customer_name"


def is_coffee_dispatch(doc):
	"""A stock row from an outturn makes the note a coffee dispatch (not a return)."""
	if doc.get("is_return"):
		return False
	codes = {r.item_code for r in doc.get("items") or [] if r.get("custom_outturn_number") and r.get("item_code")}
	return any(frappe.get_cached_value("Item", c, "is_stock_item") for c in codes)


def missing_truck_details(doc, meta=None):
	"""Labels of the truck details a coffee dispatch note still lacks (doc: a document or a dict of its values)."""
	meta = meta or doc.meta
	need = [("vehicle_no", _("Vehicle No")), ("driver_name", _("Driver Name")),
		("custom_dispatch_permit", _("Dispatch Permit No."))]
	return [label for f, label in need if meta.has_field(f) and not (doc.get(f) or "").strip()]


def require_truck(doc, method=None):
	"""Delivery Note before_submit: no coffee leaves without its truck on the note."""
	if not is_coffee_dispatch(doc):
		return
	ticket = doc.get("weighbridge_ticket")
	if ticket and not all((doc.get(f) or "").strip() for f in TRUCK_FIELDS):
		t = frappe.db.get_value("Weighbridge Ticket", ticket, ["vehicle", "driver"], as_dict=True) or {}
		if not (doc.vehicle_no or "").strip() and t.get("vehicle"):
			doc.vehicle_no = t.vehicle
		if not (doc.driver_name or "").strip() and t.get("driver"):
			doc.driver_name = t.driver
	missing = missing_truck_details(doc)
	if missing:
		frappe.throw(_("Coffee leaves the mill on a truck: fill in {0} before submitting {1}.").format(
			", ".join(frappe.bold(m) for m in missing), doc.name), title=_("Truck details missing"))


def ensure_truck_fields_up_front():
	"""Move Vehicle No and Driver Name onto the Delivery Note's main tab, under the customer
	(the dispatch permit and destination custom fields sit there too). Kept in the doctype's
	field_order Property Setter, the one Customize Form writes; an existing order is edited
	in place, never rebuilt, so other moves made there survive."""
	meta = frappe.get_meta("Delivery Note")
	if not all(meta.has_field(f) for f in TRUCK_FIELDS + (TRUCK_AFTER,)):
		return
	name = frappe.db.get_value("Property Setter", {"doc_type": "Delivery Note", "property": "field_order",
		"doctype_or_field": "DocType"}, "name")
	if name:
		order = json.loads(frappe.db.get_value("Property Setter", name, "value") or "[]")
	else:
		order = [f.fieldname for f in frappe.get_meta("Delivery Note", cached=False).fields if not f.get("is_custom_field")]
	if TRUCK_AFTER not in order:
		return
	want = [f for f in order if f not in TRUCK_FIELDS]
	at = want.index(TRUCK_AFTER) + 1
	want[at:at] = list(TRUCK_FIELDS)
	if want == order:
		return
	if name:
		frappe.db.set_value("Property Setter", name, "value", json.dumps(want))
	else:
		frappe.make_property_setter({"doctype": "Delivery Note", "doctype_or_field": "DocType",
			"property": "field_order", "value": json.dumps(want), "property_type": "Data"}, validate_fields_for_doctype=False)
	frappe.clear_cache(doctype="Delivery Note")
