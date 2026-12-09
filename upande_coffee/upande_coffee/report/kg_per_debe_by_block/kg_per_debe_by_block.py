# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Kg per Debe by Block -- the weighed weight of cherry per debe (bucket
count), by ISO week and block, from pickups that went over the weighbridge.
A truck trip (weighbridge ticket) that carried one block only tells the truth
about that block, so the single-block columns are the clean read. "Trips" are
distinct tickets: a truck carrying two pickups is one trip."""

import frappe
from frappe import _
from frappe.utils import flt, getdate, today


def execute(filters=None):
	filters = frappe._dict(filters or {})
	to_date = getdate(filters.get("to_date") or today())
	from_date = getdate(filters.get("from_date") or frappe.utils.add_days(to_date, -28))
	columns = [
		{"fieldname": "week", "label": _("Week"), "fieldtype": "Data", "width": 90},
		{"fieldname": "block", "label": _("Block"), "fieldtype": "Link", "options": "Warehouse", "width": 150},
		{"fieldname": "kg", "label": _("Kg"), "fieldtype": "Float", "width": 100},
		{"fieldname": "debes", "label": _("Debes"), "fieldtype": "Float", "width": 90},
		{"fieldname": "kg_per_debe", "label": _("Kg per debe"), "fieldtype": "Float", "precision": 2, "width": 100},
		{"fieldname": "trips", "label": _("Trips"), "fieldtype": "Int", "width": 70},
		{"fieldname": "single_block_trips", "label": _("Single-block trips"), "fieldtype": "Int", "width": 120},
		{"fieldname": "single_block_kg_per_debe", "label": _("Single-block kg per debe"), "fieldtype": "Float",
			"precision": 2, "width": 150},
	]
	rows = frappe.db.sql("""SELECT hp.name, hp.date, hp.weighbridge_ticket AS ticket, d.block, d.weight_kg,
			d.bucket_count
		FROM `tabHarvest Pickup` hp JOIN `tabHarvest Pickup Detail` d ON d.parent = hp.name
		WHERE hp.docstatus < 2 AND IFNULL(hp.weighbridge_ticket, '') != '' AND hp.date BETWEEN %s AND %s
		ORDER BY hp.date""", (from_date, to_date), as_dict=True)
	# the blocks each truck trip carried, over all its pickups' block rows (a pickup
	# dated the day before the window still rode on the same truck)
	trip_blocks = {}
	tickets = list({r.ticket for r in rows})
	if tickets:
		for t, block in frappe.db.sql("""SELECT hp.weighbridge_ticket, d.block
			FROM `tabHarvest Pickup` hp JOIN `tabHarvest Pickup Detail` d ON d.parent = hp.name
			WHERE hp.docstatus < 2 AND hp.weighbridge_ticket IN %s""", [tickets]):
			trip_blocks.setdefault(t, set()).add(block)
	groups = {}
	for r in rows:
		iso = getdate(r.date).isocalendar()
		g = groups.setdefault((f"{iso[0]}-W{iso[1]:02d}", r.block), {
			"kg": 0.0, "debes": 0.0, "trips": set(), "single": set(), "single_kg": 0.0, "single_debes": 0.0})
		g["kg"] += flt(r.weight_kg)
		g["debes"] += flt(r.bucket_count)
		g["trips"].add(r.ticket)
		if len(trip_blocks[r.ticket]) == 1:
			g["single"].add(r.ticket)
			g["single_kg"] += flt(r.weight_kg)
			g["single_debes"] += flt(r.bucket_count)
	data = [{
		"week": week, "block": block, "kg": flt(g["kg"], 3), "debes": g["debes"],
		"kg_per_debe": flt(g["kg"] / g["debes"], 2) if g["debes"] else 0,
		"trips": len(g["trips"]), "single_block_trips": len(g["single"]),
		"single_block_kg_per_debe": flt(g["single_kg"] / g["single_debes"], 2) if g["single_debes"] else 0,
	} for (week, block), g in sorted(groups.items())]
	return columns, data, None, None, _summary(from_date, to_date)


def _summary(from_date, to_date):
	row = frappe.db.sql("""SELECT COUNT(*) AS total, SUM(IFNULL(tractor, '') != '') AS with_tractor
		FROM `tabHarvest Pickup` WHERE docstatus < 2 AND date BETWEEN %s AND %s""", (from_date, to_date), as_dict=True)[0]
	total, with_t = int(row.total or 0), int(row.with_tractor or 0)
	return [{"value": flt(with_t * 100.0 / total, 1) if total else 0, "label": _("Pickups with a tractor (%)"),
		"datatype": "Percent", "indicator": "Green" if total and with_t == total else "Orange"}]
