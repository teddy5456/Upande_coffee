# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Allocate a weighed load by itself when the PC sent its trip links
(upande_sensors hook `weighbridge_auto_allocate`).

The links say what the truck carried (pickups, a bin, a bin pair, a booking),
so the allocation the office would have made is made here, as Administrator,
with auto_allocated = 1 (the intake then posts at once). Anything that goes
wrong is undone to a savepoint and the ticket stays To Allocate with a
"To check: ..." flag for the office: nothing half-posted, and the PC's push is
never failed by it. Tables → bins stays an office step.
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, strip_html

from upande_sensors.api import weighing_config
from upande_sensors.api.weighbridge import _erp_event

from upande_coffee import parchment
from upande_coffee.weighbridge import handlers

FLAG_PREFIX = "To check: "


def auto_allocate(ticket_name):
	previous = frappe.session.user
	frappe.set_user("Administrator")
	try:
		_allocate(ticket_name)
	finally:
		frappe.set_user(previous)


def _allocate(ticket_name):
	ticket = frappe.get_doc("Weighbridge Ticket", ticket_name)
	if ticket.status != "Valid" or ticket.allocation_status != "To Allocate":
		return
	if frappe.db.exists("Coffee Weighbridge Allocation", {"ticket": ticket.name, "docstatus": ["<", 2]}):
		return
	lt = weighing_config.load_type(ticket.load_type)
	build = BUILDERS.get(lt.allocation_handler if lt else None)
	if not build:
		return  # no coffee step, or one the office does (tables → bins, dispatch)

	save_point = f"wb_auto_{frappe.generate_hash(length=10)}"
	messages = len(frappe.local.message_log or [])
	frappe.db.savepoint(save_point)
	links = _links(ticket)
	try:
		fields = build(ticket, links)
		if fields is None:
			frappe.db.release_savepoint(save_point)
			if links:  # the PC sent links, but not the one this step needs
				_set_flag(ticket, _("links name no {0}").format(NEEDS[lt.allocation_handler]))
			return
		alloc = frappe.get_doc({"doctype": "Coffee Weighbridge Allocation", "ticket": ticket.name,
			"posting_date": ticket.posting_date, "auto_allocated": 1, **fields})
		frappe.flags.weighbridge_auto = True  # lets auto_allocated stand (the allocation resets it otherwise)
		try:
			alloc.insert()
			alloc.submit()
		finally:
			frappe.flags.weighbridge_auto = False
	except Exception as e:
		frappe.db.rollback(save_point=save_point)
		if frappe.local.message_log:
			del frappe.local.message_log[messages:]  # the office reads the flag, not a popup on someone's push
		_flag(ticket, e)
	else:
		frappe.db.release_savepoint(save_point)


def _flag(ticket, exc):
	"""Called inside the except block (log_error reads the live traceback)."""
	message = " ".join(strip_html(str(exc)).split()) or exc.__class__.__name__
	if _set_flag(ticket, message, action="AUTO_FAILED"):
		frappe.log_error(title=f"Weighbridge auto-allocation failed for {ticket.name}",
			reference_doctype="Weighbridge Ticket", reference_name=ticket.name)


def _set_flag(ticket, message, action="AUTO_SKIPPED"):
	"""Put a "To check:" note on a ticket still waiting for the office. A ticket
	someone allocated (or voided) meanwhile is left alone: the locking read sees
	the latest committed row, not this transaction's older snapshot."""
	now = frappe.db.get_value("Weighbridge Ticket", ticket.name, ["status", "allocation_status"], as_dict=True,
		for_update=True)
	if not now or now.status != "Valid" or now.allocation_status != "To Allocate":
		return False
	frappe.db.set_value("Weighbridge Ticket", ticket.name, "allocation_flag", FLAG_PREFIX + message[:120],
		update_modified=False)
	_erp_event(ticket, action, message)
	return True


def _links(ticket):
	links = ticket.links
	if isinstance(links, str):
		links = json.loads(links) if links.strip() else {}
	return links if isinstance(links, dict) else {}


def _bin_item(warehouse, ticket=None):
	"""The parchment item leaving the bin: the grade the operator picked when the bin
	holds it, else the bin's fixed type or the one type it holds now."""
	from upande_coffee import parchment
	from upande_coffee.post_harvest import bins

	wanted = ticket.item if ticket and ticket.item and ticket.item in parchment.type_items() else None
	return bins.bin_item(warehouse, wanted)


# Each builder: (ticket, links) -> allocation fields, or None when the links do not name what it needs.
def _cherry(ticket, links):
	records = links.get("records")
	if isinstance(records, str):
		records = [records]
	if not records:
		return None
	return {"rows": handlers._split_rows(flt(ticket.net_kg), records)}


def _internal(ticket, links):
	location = links.get("location")
	if not location:
		return None
	return {
		"sales_order": _estate_order(ticket),
		"rows": [{"parchment_type": _bin_item(location, ticket), "qty_kg": flt(ticket.net_kg, 3),
			"bags": cint(ticket.bags), "warehouse": location}],
	}


def _estate_order(ticket):
	"""The outturn lot the operator picked (ticket Batch / lot); without one, the
	weekly estate order when Coffee Settings has an Estate Order Item, else a note."""
	from upande_coffee.weighbridge import lots

	if (ticket.batch or "").strip():
		return lots.estate_order_for(ticket.batch)
	if frappe.db.get_single_value("Coffee Settings", "estate_order_item"):
		from upande_coffee.weighbridge.estate_order import week_order

		return week_order(ticket.posting_date)
	frappe.throw(_("no outturn lot on the ticket: pick it at the weighbridge or allocate by hand"))


def _outgrower(ticket, links):
	booking = links.get("booking")
	if not booking:
		return None
	item = ticket.item or frappe.db.get_single_value("Coffee Settings", "parchment_item")
	return {
		"sales_order": booking,
		"rows": [{"parchment_type": item, "qty_kg": flt(ticket.net_kg, 3), "bags": cint(ticket.bags)}],
	}


def _bin_pair(ticket, links):
	source, target = links.get("location"), links.get("to_location")
	if not (source and target):
		return None
	return {"to_warehouse": target, "rows": [{"parchment_type": _bin_item(source, ticket), "warehouse": source}]}


# What each builder needs from the links, for the "To check:" note when it is missing.
NEEDS = {
	"Coffee Cherry Intake": "records",
	"Coffee Internal Intake": "location",
	"Coffee Outgrower Intake": "booking",
	"Coffee Bin Transfer": "location and to_location",
}
BUILDERS = {
	"Coffee Cherry Intake": _cherry,
	"Coffee Internal Intake": _internal,
	"Coffee Outgrower Intake": _outgrower,
	"Coffee Bin Transfer": _bin_pair,
	# Coffee Drying Removal: an office step; links["location"] only pre-fills its form.
}
