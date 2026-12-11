# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Moisture readings on the drying tables. Coffee comes off at the target
moisture (Coffee Settings); wetter coffee is flagged, never blocked."""

import frappe
from frappe import _
from frappe.utils import flt


def set_latest(drying_table):
	if not drying_table or not frappe.db.exists("Drying Table", drying_table):
		return
	last = frappe.get_all("Moisture Reading", filters={"drying_table": drying_table},
		fields=["moisture_pct", "reading_time"], order_by="reading_time desc, creation desc", limit=1)
	frappe.db.set_value("Drying Table", drying_table, {
		"latest_moisture_pct": flt(last[0].moisture_pct) if last else 0,
		"latest_moisture_at": last[0].reading_time if last else None,
	}, update_modified=False)


def open_assignment(drying_table):
	rows = frappe.db.sql("""select da.name from `tabDrying Assignment` da
		join `tabDrying Table Entry` e on e.parent = da.name and e.parenttype = 'Drying Assignment'
		where e.drying_table = %s and da.docstatus = 0 and e.debes_quantity > 0 and ifnull(e.moved_to_bin, 0) = 0
		order by da.start_date desc, da.creation desc limit 1""", drying_table)
	return rows[0][0] if rows else None


def history(drying_table, limit=30):
	return frappe.get_all("Moisture Reading", filters={"drying_table": drying_table},
		fields=["name", "reading_time", "moisture_pct", "drying_assignment", "remarks", "owner"],
		order_by="reading_time desc", limit=int(limit or 30))


def warn_before_off(da):
	"""Warnings for the assignment's tables that are wetter than the target or
	have no reading. Shown, never blocking."""
	target = flt(frappe.db.get_single_value("Coffee Settings", "target_moisture_pct")) or 12
	out = []
	for table in sorted({r.drying_table for r in da.table_assignments if r.drying_table and flt(r.debes_quantity)}):
		pct, at = frappe.db.get_value("Drying Table", table, ["latest_moisture_pct", "latest_moisture_at"]) or (0, None)
		if not at:
			out.append(_("{0}: no moisture reading.").format(table))
		elif flt(pct) > target:
			out.append(_("{0}: last reading {1} % (target {2} %).").format(table, flt(pct, 1), flt(target, 1)))
	if out:
		frappe.msgprint("<br>".join(out), title=_("Moisture"), indicator="orange")
	return out
