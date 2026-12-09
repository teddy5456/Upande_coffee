# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Lists the weighbridge PC caches for trip links (upande_sensors hook
`weighbridge_pull_extras`). Generic shapes only: records, locations, bookings."""

import frappe
from frappe.utils import add_days, flt, now_datetime, today

from upande_coffee import parchment  # noqa: F401  (type_items is used by bins.held_kg)
from upande_coffee.post_harvest import bins
from upande_coffee.weighbridge import handlers, setup


def _has_coffee(bridge):
	crops = {(c or "").strip().casefold() for c in (bridge.get("crop_list") or [])}
	return setup.CROP.casefold() in crops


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


def _locations():
	return [
		{
			"name": r.warehouse,
			"label": r.warehouse,
			"kind": r.parchment_type or "",
			"capacity_kg": flt(r.capacity_kg),
			"held_kg": flt(sum(bins.held_kg(r.warehouse).values()), 3),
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


def pull_extras(bridge):
	if not _has_coffee(bridge):
		return {}
	return {
		"records": _records(),
		"locations": _locations(),
		"bookings": _bookings(),
		"as_of": str(now_datetime()),
	}
