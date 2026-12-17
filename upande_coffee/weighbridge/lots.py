# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Outturn lots on weighbridge tickets.

Bins → dry mill: the operator picks the outturn lot (an estate Sales Order's
outturn number, e.g. 11EM0001) from the Batch / lot list on the PC. The office
makes estate orders by hand and keeps a lot open across weeks, so the list is the
newest open estate lots, rewritten in Sensor Settings → Lists whenever an estate
order changes (submit, cancel, close, reopen: Sales Order on_change).

Outgrower and dispatch tickets get their lot from what they are allocated to (the
booking, the Delivery Note's batches): `outturn_for` reads it and the allocation
writes it onto the ticket."""

import frappe
from frappe import _
from frappe.utils import cint

from upande_sensors.api import weighing_config as wc

LOT_LIST = "batch"
LOT_LIMIT = 10
INTERNAL_HANDLER = "Coffee Internal Intake"
CLOSED = ("Closed", "Completed", "On Hold")


def _estate_customers():
	"""The estate customer (Coffee Settings); none set → no estate lots at all."""
	estate = frappe.db.get_single_value("Coffee Settings", "estate_customer")
	return [estate] if estate else []


def open_estate_lots(limit=LOT_LIMIT):
	"""Outturn numbers of the newest open (submitted, not closed) estate orders, newest first."""
	customers = _estate_customers()
	if not customers:
		return []
	return frappe.get_all(
		"Sales Order",
		filters={"customer": ["in", customers], "docstatus": 1, "status": ["not in", CLOSED],
			"custom_outturn_number": ["is", "set"]},
		pluck="custom_outturn_number", order_by="creation desc", limit=limit,
	)


def estate_order_for(lot):
	"""The open estate Sales Order whose outturn number is `lot`."""
	lot = (lot or "").strip()
	customers = _estate_customers()
	if lot and customers:
		name = frappe.db.get_value("Sales Order", {"custom_outturn_number": lot, "docstatus": 1,
			"customer": ["in", customers], "status": ["not in", CLOSED]})
		if name:
			return name
	# say why: another customer's lot, a closed one, or none
	so = frappe.db.get_value("Sales Order", {"custom_outturn_number": lot, "docstatus": 1},
		["customer", "status"], as_dict=True) if lot else None
	if not so:
		frappe.throw(_("outturn lot {0} is not a submitted order").format(lot or "?"))
	if so.customer not in customers:
		frappe.throw(_("outturn lot {0} is {1}'s, not the estate's").format(lot, so.customer))
	frappe.throw(_("outturn lot {0} is {1}").format(lot, so.status))


@frappe.whitelist()
def lot_order(lot):
	"""For the allocation form: the estate order of a ticket's lot, or None."""
	frappe.has_permission("Coffee Weighbridge Allocation", "create", throw=True)
	try:
		return estate_order_for(lot)
	except frappe.ValidationError:
		frappe.clear_last_message()
		return None


@frappe.whitelist()
def bin_contents(warehouse):
	"""For the allocation form: what the bin holds now, by type."""
	from upande_coffee.post_harvest import bins

	frappe.has_permission("Coffee Weighbridge Allocation", "create", throw=True)
	return bins.contents(warehouse)


def _lot_crops():
	"""Crops with a dry-mill load type: only those get the lot list."""
	return sorted({lt.crop for lt in wc.load_types(active_only=False) if lt.allocation_handler == INTERNAL_HANDLER})


def sync_lot_list(doc=None, method=None):
	"""Rewrite the lot pick list (Sensor Settings → Lists, list `batch`, the dry-mill
	crops) with the open estate lots, and keep it "only listed". Saves only on a
	change. Never fails the Sales Order that triggered it: errors are logged."""
	if doc is not None and doc.get("customer") not in _estate_customers():
		return
	save_point = f"wb_lots_{frappe.generate_hash(length=8)}"
	messages = len(frappe.local.message_log or [])
	frappe.db.savepoint(save_point)
	try:
		_sync()
	except Exception:
		frappe.db.rollback(save_point=save_point)
		if frappe.local.message_log:
			del frappe.local.message_log[messages:]  # the order saved: no red popup for a side list
		frappe.log_error(title="Weighbridge outturn lot list sync failed")
	else:
		frappe.db.release_savepoint(save_point)


def _sync():
	if not frappe.db.exists("DocType", wc.SETTINGS):
		return
	crops = _lot_crops()
	if not crops or not _estate_customers():
		return  # no dry-mill load type or no estate customer: leave the lists alone
	lots = open_estate_lots()
	settings = frappe.get_doc(wc.SETTINGS)
	norm = {wc._norm(c) for c in crops}
	ours = lambda r: r.list == LOT_LIST and wc._norm(r.crop or "") in norm  # noqa: E731
	have = [(r.crop, r.value) for r in settings.get("list_values") or [] if ours(r)]
	want = [(c, lot) for c in crops for lot in lots]
	rule = next((r for r in settings.get("list_rules") or [] if r.list == LOT_LIST), None)
	if have == want and (not lots or (rule and cint(rule.only_listed))):
		return
	settings.set("list_values", [r for r in settings.get("list_values") or [] if not ours(r)])
	for crop, lot in want:
		settings.append("list_values", {"list": LOT_LIST, "value": lot, "crop": crop})
	# "only listed" applies to the batch field of every crop: switch it on only with lots to pick
	if lots:
		if rule:
			rule.only_listed = 1
		else:
			settings.append("list_rules", {"list": LOT_LIST, "only_listed": 1})
	try:  # drop grants whose target is gone, as the form's onload does, so a dead link cannot fail the save
		from upande_sensors.upande_sensors.doctype.sensor_settings.sensor_settings import hydrate_access_permissions

		hydrate_access_permissions(settings)
	except ImportError:
		pass
	settings.flags.ignore_permissions = True
	settings.save()


# ── the lot an allocation carries ──────────────────────────────────────────
def _dn_batches(dn_name):
	"""(batch, item) pairs on a Delivery Note: batch_no on the row, or its bundle's entries."""
	out = []
	for r in frappe.get_all("Delivery Note Item", filters={"parent": dn_name, "parenttype": "Delivery Note"},
			fields=["item_code", "batch_no", "serial_and_batch_bundle"]):
		if r.batch_no:
			out.append((r.batch_no, r.item_code))
		elif r.serial_and_batch_bundle:
			for b in frappe.get_all("Serial and Batch Entry", filters={"parent": r.serial_and_batch_bundle},
					pluck="batch_no"):
				if b:
					out.append((b, r.item_code))
	return out


def outturn_for(alloc):
	"""The outturn lot(s) an allocation moved: its Sales Order's outturn number
	(intakes), or the outturns of its Delivery Note's batches (dispatch). Blank otherwise."""
	if alloc.get("sales_order"):
		return frappe.db.get_value("Sales Order", alloc.sales_order, "custom_outturn_number") or ""
	if alloc.get("delivery_note"):
		from upande_coffee.api.contractapi import lot_outturn

		return ", ".join(sorted({lot_outturn(b, item) for b, item in _dn_batches(alloc.delivery_note)}))[:140]
	return ""
