# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Lists the weighbridge PC caches for trip links (upande_sensors hook
`weighbridge_pull_extras`). Generic shapes only: records, locations, bookings."""

import json

import frappe
from frappe.utils import add_days, flt, now_datetime, today

from upande_sensors.api import weighing_config as wc

from upande_coffee import parchment  # noqa: F401  (type_items is used by bins.held_kg)
from upande_coffee.post_harvest import bins
from upande_coffee.weighbridge import handlers


def _has_coffee(bridge):
	"""The scale weighs coffee when one of its crops has a load type whose next step
	is a coffee one, whatever the crop is called."""
	return any(lt.allocation_handler in handlers.HANDLERS for lt in wc.load_types(bridge.get("crop_list") or []))


def _load_types_by_handler(*names):
	"""{load type name: allocation handler} for the given coffee next steps (renamed load types included)."""
	return {lt.name: lt.allocation_handler for lt in wc.load_types(active_only=False) if lt.allocation_handler in names}


def _records():
	pickups = frappe.get_all(
		"Harvest Pickup",
		filters={
			"docstatus": 0,
			"workflow_state": ["in", list(handlers.OPEN_PICKUP_STATES)],
			"date": [">=", add_days(today(), -1)],
		},
		or_filters=[["weighbridge_ticket", "is", "not set"]],
		fields=["name", "date", "tractor", "total_buckets"],
		order_by="date desc, name desc",
		limit=500,
	)
	if not pickups:
		return []
	names = [p.name for p in pickups]
	parts = {}
	for r in frappe.get_all("Harvest Pickup Detail", filters={"parent": ["in", names], "parenttype": "Harvest Pickup"},
			fields=["parent", "block", "bucket_count"], order_by="parent, idx"):
		parts.setdefault(r.parent, []).append({"label": r.block, "count": int(r.bucket_count or 0)})
	tractors = [p.tractor for p in pickups if p.tractor]
	plates = {}
	if tractors:
		plates = dict(frappe.get_all("Asset", filters={"name": ["in", tractors]}, fields=["name", "asset_name"], as_list=True))
	out = []
	for p in pickups:
		vehicle = (plates.get(p.tractor) or "").strip().upper() if p.tractor else ""
		rows = parts.get(p.name, [])
		out.append({
			"name": p.name,
			"date": str(p.date),
			"vehicle": vehicle,
			"vehicle_key": vehicle.replace(" ", ""),
			"count": int(p.total_buckets or 0),
			"count_label": "debes",
			"lines": [f"Blocks {', '.join(r['label'] for r in rows if r['label'])}"] if rows else [],
			"parts": rows,
		})
	return out


def _ticket_links(links):
	if isinstance(links, str):
		try:
			links = json.loads(links) if links.strip() else {}
		except ValueError:
			return {}
	return links if isinstance(links, dict) else {}


def _waiting(as_of):
	"""{bin: kg} weighed into (+) or out of (-) each bin but not yet in the books:
	- tickets still To Allocate made before `as_of` (the PC adds the ones it made
	  after `as_of` itself, so none is counted twice): tables → bins into the bin,
	  bins → dry mill out of it, bin → bin out of one and into the other;
	- tables → bins trips allocated to a Drying Assignment that is still open
	  (its repack posts only when it closes);
	- bins → dry mill trips whose Coffee Intake is still a draft."""
	types = _load_types_by_handler("Coffee Drying Removal", "Coffee Internal Intake", "Coffee Bin Transfer")
	out = {}

	def add(warehouse, kg):
		if warehouse:
			out[warehouse] = out.get(warehouse, 0) + flt(kg)

	if types:
		for t in frappe.get_all("Weighbridge Ticket",
				filters={"status": "Valid", "allocation_status": "To Allocate", "load_type": ["in", list(types)],
					"created_at": ["<", as_of], "links": ["is", "set"]},
				fields=["load_type", "net_kg", "links"], limit=2000):
			links, handler = _ticket_links(t.links), types.get(t.load_type)
			if handler == "Coffee Drying Removal":
				add(links.get("location"), t.net_kg)
			elif handler == "Coffee Internal Intake":
				add(links.get("location"), -flt(t.net_kg))
			elif handler == "Coffee Bin Transfer" and links.get("location") and links.get("to_location"):
				add(links["location"], -flt(t.net_kg))
				add(links["to_location"], t.net_kg)
	for r in frappe.db.sql("""SELECT r.target_bin AS bin, SUM(r.final_weight_kg) AS kg
			FROM `tabDrying Type Removal` r JOIN `tabDrying Assignment` da ON da.name = r.parent
			WHERE da.docstatus = 0 AND r.parenttype = 'Drying Assignment'
				AND IFNULL(r.weighbridge_ticket, '') != '' AND IFNULL(r.target_bin, '') != ''
			GROUP BY r.target_bin""", as_dict=True):
		add(r.bin, r.kg)
	for r in frappe.db.sql("""SELECT i.source_warehouse AS bin, SUM(i.qty_kg) AS kg
			FROM `tabCoffee Intake Item` i JOIN `tabCoffee Intake` c ON c.name = i.parent
			WHERE c.docstatus = 0 AND c.is_internal = 1 AND IFNULL(c.weighbridge_ticket, '') != ''
				AND IFNULL(i.source_warehouse, '') != ''
			GROUP BY i.source_warehouse""", as_dict=True):
		add(r.bin, -flt(r.kg))
	return out


def _locations(as_of=None):
	waiting = _waiting(as_of or now_datetime())
	return [
		{
			"name": r.warehouse,
			"label": r.warehouse,
			"kind": r.parchment_type or "",
			"item": bins.single_item(r.warehouse),  # the PC preselects this grade on a trip out of the bin
			"capacity_kg": flt(r.capacity_kg),
			# what the books hold plus the weighed loads still on their way into / out of them
			"held_kg": flt(sum(bins.held_kg(r.warehouse).values()) + waiting.get(r.warehouse, 0), 3),
			"active": r.active,
		}
		for r in bins.bin_rows(active_only=False)
	]


def _bookings():
	so_rows = frappe.get_all(
		"Sales Order",
		filters={
			"docstatus": 1,
			"custom_outturn_number": ["is", "set"],
			"transaction_date": [">=", add_days(today(), -30)],
		},
		fields=["name", "customer", "custom_outturn_number", "transaction_date"],
		order_by="transaction_date desc, name desc",
		limit=500,
	)
	if not so_rows:
		return []
	customers = list({r.customer for r in so_rows if r.customer})
	internal = set(frappe.get_all("Customer", filters={"name": ["in", customers], "is_internal_customer": 1}, pluck="name"))
	taken = set(frappe.get_all("Coffee Intake", filters={"docstatus": ["<", 2], "sales_order": ["in", [r.name for r in so_rows]]},
		pluck="sales_order"))
	return [
		{"name": r.name, "party": r.customer, "label": r.custom_outturn_number, "date": str(r.transaction_date)}
		for r in so_rows if r.customer not in internal and r.name not in taken
	]


def _guarded(key, build, *args):
	"""One list; a failure is logged and gives an empty list, never the others.
	pull / pull_extras are GETs whose transaction is rolled back, so the Error Log
	is a deferred insert (written from the cache by the scheduler)."""
	try:
		return build(*args)
	except Exception:
		frappe.log_error(title=f"Weighbridge pull extras: coffee {key} failed", defer_insert=True)
		return []


def pull_extras(bridge):
	if not _has_coffee(bridge):
		return {}
	as_of = now_datetime()
	return {
		"records": _guarded("records", _records),
		"locations": _guarded("locations", _locations, as_of),
		"bookings": _guarded("bookings", _bookings),
		"as_of": str(as_of),
	}
