# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Kg per Debe by Block -- the weighed weight of cherry per debe (bucket
count), by ISO week and block, from pickups that went over the weighbridge.
A pickup that carried one block only tells the truth about that block, so the
single-block columns are the clean read."""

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
	rows = frappe.db.sql("""SELECT hp.name, hp.date, d.block, d.weight_kg, d.bucket_count,
			(SELECT COUNT(DISTINCT x.block) FROM `tabHarvest Pickup Detail` x WHERE x.parent = hp.name) AS blocks
		FROM `tabHarvest Pickup` hp JOIN `tabHarvest Pickup Detail` d ON d.parent = hp.name
		WHERE hp.docstatus < 2 AND IFNULL(hp.weighbridge_ticket, '') != '' AND hp.date BETWEEN %s AND %s
		ORDER BY hp.date""", (from_date, to_date), as_dict=True)
	groups = {}
	for r in rows:
		iso = getdate(r.date).isocalendar()
		g = groups.setdefault((f"{iso[0]}-W{iso[1]:02d}", r.block), {
			"kg": 0.0, "debes": 0.0, "pickups": set(), "single": set(), "single_kg": 0.0, "single_debes": 0.0})
		g["kg"] += flt(r.weight_kg)
		g["debes"] += flt(r.bucket_count)
		g["pickups"].add(r.name)
		if r.blocks == 1:
			g["single"].add(r.name)
			g["single_kg"] += flt(r.weight_kg)
			g["single_debes"] += flt(r.bucket_count)
	data = [{
		"week": week, "block": block, "kg": flt(g["kg"], 3), "debes": g["debes"],
		"kg_per_debe": flt(g["kg"] / g["debes"], 2) if g["debes"] else 0,
		"trips": len(g["pickups"]), "single_block_trips": len(g["single"]),
		"single_block_kg_per_debe": flt(g["single_kg"] / g["single_debes"], 2) if g["single_debes"] else 0,
	} for (week, block), g in sorted(groups.items())]
	return columns, data, None, None, _summary(from_date, to_date)


def _summary(from_date, to_date):
	row = frappe.db.sql("""SELECT COUNT(*) AS total, SUM(IFNULL(tractor, '') != '') AS with_tractor
		FROM `tabHarvest Pickup` WHERE docstatus < 2 AND date BETWEEN %s AND %s""", (from_date, to_date), as_dict=True)[0]
	total, with_t = int(row.total or 0), int(row.with_tractor or 0)
	return [{"value": flt(with_t * 100.0 / total, 1) if total else 0, "label": _("Pickups with a tractor (%)"),
		"datatype": "Percent", "indicator": "Green" if total and with_t == total else "Orange"}]
