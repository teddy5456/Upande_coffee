# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Coffee Stock Stages — the factory's monthly stocks sheet, from the books.

Same shape as "Coffee Summary 2026/27": one row per parchment type with the
debes and kg on the drying tables, the kg in each bin, their total, what was
issued to the mill in the period and the approximate clean coffee; clean
coffee by grade underneath; cherry picked and cherry still in the wet mill on
top. Every figure is a stock balance on the 'As On' date (or a movement in
the period), so the report can be laid next to the sheet line by line."""

import frappe
from frappe import _
from frappe.utils import flt, getdate, today
from erpnext.stock.utils import get_stock_balance

from upande_coffee import parchment


def execute(filters=None):
	filters = frappe._dict(filters or {})
	to_date = getdate(filters.get("to_date") or today())
	from_date = getdate(filters.get("from_date") or _season_start(to_date))
	s = frappe.get_cached_doc("Coffee Settings")
	company = frappe.db.get_value("Warehouse", s.wet_mill_warehouse, "company")
	bins = parchment.bin_warehouses(company)
	tables = s.get("drying_tables_warehouse")

	def bal(item, wh):
		return balance(item, wh, to_date) if item and wh else 0

	rows = []
	for ptype in frappe.get_all("Parchment Type", order_by="creation asc", pluck="name"):
		item = parchment.item_for_type(ptype)
		row = {"ptype": ptype, "item": item}
		row["tables_kg"] = bal(item, tables)
		per_debe = parchment.kg_per_debe(ptype) if parchment.SHEET_DEFAULTS.get(ptype) or frappe.db.get_value(
			"Parchment Type", ptype, "kg_per_debe") else 0
		row["tables_debes"] = flt(row["tables_kg"] / per_debe, 0) if per_debe else 0
		for i, b in enumerate(bins):
			row[f"bin_{i}"] = bal(item, b)
		row["bins_kg"] = sum(row[f"bin_{i}"] for i in range(len(bins)))
		row["total_kg"] = row["tables_kg"] + row["bins_kg"]
		row["issued_kg"] = _issued_to_mill(item, s.dry_mill_warehouse, from_date, to_date)
		row["dry_mill_kg"] = bal(item, s.dry_mill_warehouse)
		row["clean_factor"] = parchment.clean_factor(ptype)
		row["appx_clean_kg"] = row["total_kg"] * row["clean_factor"]
		if any(flt(row[k]) for k in ("total_kg", "issued_kg", "dry_mill_kg")) or ptype in parchment.SHEET_DEFAULTS:
			rows.append(row)

	# the old generic item, until a reconciliation clears it
	legacy = s.parchment_item
	if legacy and legacy not in {r["item"] for r in rows}:
		row = {"ptype": _("Ungraded ({0})").format(legacy), "item": legacy, "tables_kg": bal(legacy, tables),
			"tables_debes": 0}
		for i, b in enumerate(bins):
			row[f"bin_{i}"] = bal(legacy, b)
		row["bins_kg"] = sum(row[f"bin_{i}"] for i in range(len(bins)))
		row["total_kg"] = row["tables_kg"] + row["bins_kg"]
		row["issued_kg"] = 0
		row["dry_mill_kg"] = bal(legacy, s.dry_mill_warehouse)
		row["appx_clean_kg"] = 0
		if row["total_kg"] or row["dry_mill_kg"]:
			rows.append(row)

	num = ["tables_debes", "tables_kg", "bins_kg", "total_kg", "issued_kg", "dry_mill_kg", "appx_clean_kg"]
	num += [f"bin_{i}" for i in range(len(bins))]
	total = {"ptype": _("TOTAL"), "bold": 1}
	for k in num:
		total[k] = sum(flt(r.get(k)) for r in rows)
	rows.append(total)

	cherry_picked = _cherry_picked(from_date, to_date)
	cherry_wet = bal(s.cherry_item, s.wet_mill_warehouse)
	grades = _clean_by_grade(s.milled_store_warehouse, to_date)
	clean_total = sum(grades.values())
	ratio = flt(s.get("cherry_to_clean_ratio")) or 7

	summary = [
		{"label": _("Cherry picked {0} – {1}").format(frappe.format(from_date, "Date"),
			frappe.format(to_date, "Date")), "value": cherry_picked, "datatype": "Float", "indicator": "Blue"},
		{"label": _("Cherry in wet mill"), "value": cherry_wet, "datatype": "Float",
			"indicator": "Red" if cherry_wet > 0 else "Green"},
		{"label": _("On the tables (kg)"), "value": total["tables_kg"], "datatype": "Float", "indicator": "Orange"},
		{"label": _("In the bins (kg)"), "value": total["bins_kg"], "datatype": "Float", "indicator": "Orange"},
		{"label": _("Issued to mill"), "value": total["issued_kg"], "datatype": "Float", "indicator": "Blue"},
		{"label": _("Clean coffee in store"), "value": clean_total, "datatype": "Float", "indicator": "Green"},
		{"label": _("Appx clean: parchment + clean store"), "value": total["appx_clean_kg"] + clean_total,
			"datatype": "Float", "indicator": "Green"},
		{"label": _("Cherry ÷ {0}").format(ratio), "value": cherry_picked / ratio, "datatype": "Float",
			"indicator": "Grey"},
	]
	message = _grade_table(grades)
	return _columns(bins), rows, message, None, summary


def _season_start(to_date):
	start = frappe.db.get_value(
		"Coffee Season", {"start_date": ["<=", to_date]}, "start_date", order_by="start_date desc"
	)
	return start or getdate(f"{to_date.year if to_date.month >= 7 else to_date.year - 1}-07-01")


def _issued_to_mill(item, dry_mill, from_date, to_date):
	"""Parchment moved into the dry mill from our own bins (estate intakes are
	Material Transfers; outgrowers' parchment arrives as Material Receipts)."""
	return flt(frappe.db.sql(
		"""SELECT COALESCE(SUM(sle.actual_qty), 0) FROM `tabStock Ledger Entry` sle
		JOIN `tabStock Entry` se ON se.name = sle.voucher_no
		WHERE sle.voucher_type = 'Stock Entry' AND sle.is_cancelled = 0 AND sle.actual_qty > 0
		  AND sle.item_code = %s AND sle.warehouse = %s AND se.purpose = 'Material Transfer'
		  AND sle.posting_date BETWEEN %s AND %s""",
		(item, dry_mill, from_date, to_date),
	)[0][0])


def _cherry_picked(from_date, to_date):
	return flt(frappe.db.sql(
		"""SELECT COALESCE(SUM(IF(received_weight_kg > 0, received_weight_kg, total_weight_kg)), 0)
		FROM `tabHarvest Pickup` WHERE docstatus = 1 AND date BETWEEN %s AND %s""",
		(from_date, to_date),
	)[0][0])


def balance(item, wh, on_date):
	"""Stock on a date. Today (the dashboard): everything recorded so far,
	straight from the Bin, so a count or a move shows the moment it is saved,
	whatever time it was dated. A past date: the balance at the end of that
	day, the same figure as ERPNext's Stock Balance report."""
	if getdate(on_date) >= getdate(today()):
		return flt(frappe.db.get_value("Bin", {"item_code": item, "warehouse": wh}, "actual_qty"))
	return flt(get_stock_balance(item, wh, on_date, "23:59:59"))


def _clean_by_grade(store, to_date):
	out = {}
	for item in frappe.get_all("Item", filters={"item_group": "Coffee-Grades"}, pluck="name", order_by="name"):
		kg = balance(item, store, to_date)
		if kg:
			out[item.replace("Coffee Grade ", "")] = kg
	return out


def _grade_table(grades):
	if not grades:
		return "<p>No clean coffee in the store.</p>"
	cells = "".join(
		f"<tr><td>{frappe.utils.escape_html(g)}</td><td style='text-align:right'>{kg:,.0f}</td>"
		f"<td style='text-align:right'>{kg / 60:,.1f}</td></tr>"
		for g, kg in grades.items()
	)
	total = sum(grades.values())
	return (
		"<b>Mill stocks — clean coffee by grade</b>"
		"<table class='table table-bordered' style='width:auto;margin-top:6px'>"
		"<tr><th>Grade</th><th>Kgs</th><th>60 kg bags</th></tr>"
		f"{cells}<tr><th>Total</th><th style='text-align:right'>{total:,.0f}</th>"
		f"<th style='text-align:right'>{total / 60:,.1f}</th></tr></table>"
	)


def _columns(bins):
	f = lambda label, name, width=95, ftype="Float", precision=0: {  # noqa: E731
		"label": label, "fieldname": name, "fieldtype": ftype, "width": width, "precision": precision}
	cols = [
		{"label": _("Grade"), "fieldname": "ptype", "fieldtype": "Data", "width": 120},
		f(_("Tables Debes"), "tables_debes"),
		f(_("Tables Kgs"), "tables_kg"),
	]
	cols += [f(b.rsplit(" - ", 1)[0], f"bin_{i}", 85) for i, b in enumerate(bins)]
	cols += [
		f(_("Bins Sub Total"), "bins_kg", 110),
		f(_("Totals"), "total_kg", 105),
		f(_("Issue to Mill"), "issued_kg", 105),
		f(_("Dry Mill Now"), "dry_mill_kg", 105),
		f(_("Appx Clean"), "appx_clean_kg", 105),
	]
	return cols
