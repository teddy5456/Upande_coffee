# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Take-offs: coffee leaves the drying tables in trips.

A trip is some dry kg of one coffee type from one Drying Assignment, into one
bin, on one day, ticking which of that type's tables are now empty (none, some
or all). Each trip posts its own Stock Entry at once, so the bins are right the
moment the truck tips. The trip that empties the last table of a type takes
every wet kg still on the tables for it, so the whole drying loss lands there
and the totals come out exact."""

import json

import frappe
from frappe import _
from frappe.utils import flt, getdate, nowtime, today

from upande_coffee import parchment
from upande_coffee.post_harvest import bins
from upande_coffee.stock import apply_coffee_defaults
from upande_coffee.upande_coffee.doctype.drying_assignment.drying_assignment import (
	_cancel_entry,
	_company,
	_new_entry,
	_parchment_row,
	_refresh_drying_table,
	_settings,
)


def trips(doc):
	return list(doc.get("early_removals") or [])


def still_on(doc):
	"""Per coffee type: wet kg loaded, wet kg taken off so far, wet kg left, and the tables still holding it."""
	out = {}
	for r in doc.table_assignments:
		if not r.coffee_type or flt(r.debes_quantity) <= 0:
			continue
		t = out.setdefault(r.coffee_type, {"loaded_wet": 0, "taken_wet": 0, "remaining_wet": 0, "tables_on": []})
		t["loaded_wet"] = flt(t["loaded_wet"] + flt(r.initial_weight_kg), 3)
		if not r.moved_to_bin and r.drying_table not in t["tables_on"]:
			t["tables_on"].append(r.drying_table)
	for r in trips(doc):
		if r.stock_entry and r.coffee_type in out:
			out[r.coffee_type]["taken_wet"] = flt(out[r.coffee_type]["taken_wet"] + flt(r.wet_kg), 3)
	for t in out.values():
		t["remaining_wet"] = flt(max(t["loaded_wet"] - t["taken_wet"], 0), 3)
	return out


def _tables(emptied):
	if isinstance(emptied, str):
		# a JSON list from a client, or the comma-separated text the trip rows store
		emptied = json.loads(emptied) if emptied.strip().startswith("[") else emptied.split(",")
	out = []
	for t in emptied or []:
		t = str(t).strip()
		if t and t not in out:
			out.append(t)
	return out


@frappe.whitelist(methods=["POST"])
def take_off(assignment, coffee_type, dry_kg, target_bin, emptied_tables=None, moisture_pct=None,
		posting_date=None):
	"""One trip off the tables, for a user with write access to the assignment."""
	frappe.has_permission("Drying Assignment", "write", assignment, throw=True)
	return _take_off(assignment, coffee_type, dry_kg, target_bin, emptied_tables, moisture_pct, posting_date)


def _take_off(assignment, coffee_type, dry_kg, target_bin, emptied_tables=None, moisture_pct=None,
		posting_date=None, weighbridge_ticket=None):
	"""One trip off the tables. Posts its Stock Entry now; returns what moved.
	No permission check: callers (the weighbridge handler) have done their own."""
	doc = frappe.get_doc("Drying Assignment", assignment, for_update=True)
	if doc.docstatus != 0:
		frappe.throw(_("{0} is already submitted: nothing more can come off its tables.").format(assignment))
	dry = flt(dry_kg, 3)
	if dry <= 0:
		frappe.throw(_("Enter the dry kg this trip carried."))
	if not target_bin:
		frappe.throw(_("Choose the bin for the {0}.").format(coffee_type))
	day = getdate(posting_date or today())
	if day < getdate(doc.start_date):
		frappe.throw(_("A trip cannot be dated before the batch went on the tables ({0}).").format(doc.start_date))
	if day > getdate(today()):
		frappe.throw(_("A trip cannot be dated in the future."))

	if not doc.load_stock_entry:
		doc.sync_tables_stock()
		doc.reload()
	state = still_on(doc)
	if coffee_type not in state:
		frappe.throw(_("{0} has no {1} on its tables.").format(assignment, coffee_type))
	cur = state[coffee_type]
	if not cur["tables_on"]:
		frappe.throw(_("All the {0} on {1} is already off its tables.").format(coffee_type, assignment))
	emptied = _tables(emptied_tables)
	for t in emptied:
		if t in cur["tables_on"]:
			continue
		if any(r.drying_table == t and r.coffee_type == coffee_type for r in doc.table_assignments):
			frappe.throw(_("{0} is already empty of {1}.").format(t, coffee_type))
		frappe.throw(_("{0} has no {1} from {2}.").format(t, coffee_type, assignment))

	closing = bool(emptied) and set(emptied) == set(cur["tables_on"])
	wet_out = cur["remaining_wet"] if closing else min(dry, cur["remaining_wet"])
	wet_out = flt(wet_out, 3)

	warnings = []
	dry_total = flt(sum(flt(r.final_weight_kg) for r in trips(doc) if r.coffee_type == coffee_type and r.stock_entry) + dry, 3)
	if dry_total > cur["loaded_wet"] + 0.001:
		warnings.append(_("{0}: {1} kg dry is more than the {2} kg wet that went on the tables.").format(
			coffee_type, flt(dry_total, 1), flt(cur["loaded_wet"], 1)))

	item = parchment.item_for_type(parchment.parchment_type_for(coffee_type))
	bins.check_targets({(item, target_bin): dry})

	settings = _settings()
	# 14:00 sits after the day's load entry (13:00); a trip dated today must not be stamped in the future
	at = min(nowtime(), "14:00:00") if day == getdate(today()) else "14:00:00"
	se = _new_entry("Repack" if wet_out > 0 else "Material Receipt", day,
		f"Drying Assignment {doc.name}: {coffee_type} trip -> {target_bin}", _company(settings), posting_time=at)
	if wet_out > 0:
		se.append("items", {"item_code": item, "qty": wet_out, "uom": "Kilogram",
			"s_warehouse": settings.drying_tables_warehouse, "allow_zero_valuation_rate": 1})
	se.append("items", _parchment_row(item, dry, t_warehouse=target_bin))
	apply_coffee_defaults(se)
	se.insert(ignore_permissions=True)
	se.submit()

	doc.append("early_removals", {
		"drying_table": emptied[0] if emptied else "", "coffee_type": coffee_type, "wet_kg": wet_out,
		"final_weight_kg": dry, "target_bin": target_bin, "moisture_pct": flt(moisture_pct) or None,
		"posting_date": day, "stock_entry": se.name, "weighbridge_ticket": weighbridge_ticket,
		"emptied_tables": ",".join(emptied),
	})
	for r in doc.table_assignments:
		if r.coffee_type == coffee_type and r.drying_table in emptied:
			r.moved_to_bin = 1
	doc.flags.ignore_permissions = True
	doc.save()
	for t in emptied:
		_refresh_drying_table(t)
	closed = close_if_done(doc)
	return {"stock_entry": se.name, "wet_kg": flt(wet_out, 2), "dry_kg": flt(dry, 2), "closed_type": closing,
		"closed_assignment": closed, "warnings": warnings}


def close_if_done(doc):
	"""Submit the assignment itself once no table holds any of its coffee. Posts nothing new: every kg
	already left in a trip. End date = the day of the last trip. True if it submitted."""
	if doc.docstatus != 0 or any(v["tables_on"] for v in still_on(doc).values()):
		return False
	days = [getdate(r.posting_date) for r in trips(doc) if r.stock_entry and r.posting_date]
	if not days:
		return False
	doc.end_date = max(days)
	doc.drying_status = "Completed"
	doc.completed_drying = 1
	doc.flags.ignore_permissions = True
	doc.submit()
	return True


@frappe.whitelist(methods=["POST"])
def undo_trip(assignment, stock_entry):
	"""Cancel a trip's stock entry, drop its row and put its emptied tables back. Newest trip of a type first."""
	frappe.has_permission("Drying Assignment", "write", assignment, throw=True)
	return _undo_trip(assignment, stock_entry, reopen=True)


def _undo_trip(assignment, stock_entry, reopen=False):
	"""undo_trip without the permission check: the weighbridge cancel has done its own.
	reopen: the batch closed itself on its last trip, so undoing that newest trip puts it back in draft."""
	doc = frappe.get_doc("Drying Assignment", assignment, for_update=True)
	if reopen:
		row0 = next((r for r in trips(doc) if r.stock_entry == stock_entry), None)
		if row0 and row0.weighbridge_ticket:
			frappe.throw(_("Cancel the weighbridge allocation for ticket {0} instead.").format(row0.weighbridge_ticket))
	if doc.docstatus == 1 and reopen:
		from upande_coffee.upande_coffee.doctype.drying_assignment.drying_assignment import is_trip

		if doc.linked_repack_entry or doc.repack_created or not all(is_trip(r) for r in doc.get("early_removals") or []):
			frappe.throw(_("{0} was submitted the old way: cancel it instead.").format(assignment))
		last = trips(doc)[-1:]
		if not last or last[0].stock_entry != stock_entry:
			frappe.throw(_("{0} closed on its last trip: undo that trip first.").format(assignment))
		# a trip-closed assignment holds no document of its own (its stock is in the trips' entries), so draft it again
		frappe.db.set_value("Drying Assignment", assignment, {"docstatus": 0, "drying_status": "In Progress",
			"completed_drying": 0, "end_date": None}, update_modified=False)
		doc = frappe.get_doc("Drying Assignment", assignment, for_update=True)
		doc.add_comment("Edit", f"Reopened: closing trip {stock_entry} undone")
	if doc.docstatus != 0:
		frappe.throw(_("{0} is submitted: cancel it instead.").format(assignment))
	rows = trips(doc)
	row = next((r for r in rows if r.stock_entry == stock_entry), None)
	if not row:
		frappe.throw(_("{0} is not a trip of {1}.").format(stock_entry, assignment))
	later = [r for r in rows if r.coffee_type == row.coffee_type and r.idx > row.idx and r.stock_entry]
	if later:
		nxt = later[-1]
		which = _("{0} (weighbridge ticket {1})").format(nxt.stock_entry, nxt.weighbridge_ticket) \
			if nxt.weighbridge_ticket else nxt.stock_entry
		frappe.throw(_("Undo the later {0} trip {1} first.").format(row.coffee_type, which))
	tables = [t.strip() for t in (row.emptied_tables or "").split(",") if t.strip()]
	_cancel_entry(stock_entry)
	doc.set("early_removals", [r for r in doc.early_removals if r.name != row.name])
	doc.flags.ignore_permissions = True
	doc.save()  # validate re-derives each table row's moved_to_bin from the trips left
	for t in tables:
		_refresh_drying_table(t)
	return {"ok": 1}
