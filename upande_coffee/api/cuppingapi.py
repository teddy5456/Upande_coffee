# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Final Quality Analysis Report (cupping) for the coffee dashboard: the guide,
the report list, and the popup's read / save / submit / re-cup."""

import json

import frappe
from frappe import _
from frappe.utils import cint, getdate, nowdate

from upande_coffee.quality import cupping
from upande_coffee.upande_coffee.doctype.coffee_quality_analysis.coffee_quality_analysis import (
	CLASS_FIELDS, MULTI, SINGLE)

DT = "Coffee Quality Analysis"
TEXT_FIELDS = ("serial_no", "date_cupped", "grower_name_code", "coffee_year", "comments", "cupped_by")


@frappe.whitelist()
def get_guide():
	"""The Cupping Marks guide and every option list, in form order."""
	frappe.has_permission("Cupping Marks Band", "read", throw=True)
	options = {}
	for o in frappe.get_all("Cupping Option", fields=["name", "option_list", "value", "disabled"],
			order_by="option_list asc, sort_order asc, value asc"):
		options.setdefault(o.option_list, []).append({"name": o.name, "value": o.value, "disabled": cint(o.disabled)})
	return {"bands": cupping.bands(), "classes": cupping.classes(), "options": options,
		"single": SINGLE, "multi": MULTI, "class_fields": list(CLASS_FIELDS), "max_mark": cupping.MAX_MARK}


@frappe.whitelist()
def lookup_mark(mark):
	return cupping.band_for_mark(mark)


@frappe.whitelist()
def list_reports(outturn=None, grower=None, coffee_year=None, from_date=None, to_date=None, cup_quality=None, limit=300):
	frappe.has_permission(DT, "read", throw=True)
	f = {"docstatus": ["<", 2]}
	if outturn:
		f["outturn_no"] = ["like", "%{0}%".format(outturn.strip())]
	if grower:
		f["grower_name_code"] = ["like", "%{0}%".format(grower.strip())]
	if coffee_year:
		f["coffee_year"] = coffee_year
	if cup_quality:
		f["cup_quality"] = cup_quality
	if from_date and to_date:
		f["date_cupped"] = ["between", [getdate(from_date), getdate(to_date)]]
	elif from_date:
		f["date_cupped"] = [">=", getdate(from_date)]
	elif to_date:
		f["date_cupped"] = ["<=", getdate(to_date)]
	rows = frappe.get_list(DT, filters=f, fields=["name", "docstatus", "outturn_no", "outturn_statement", "grower_name_code",
		"date_cupped", "coffee_year", "green_quality", "roast_quality", "cup_quality", "cup_quality_label", "cupped_by",
		"checked_by", "cup_label_warning"], order_by="date_cupped desc, creation desc", limit_page_length=cint(limit) or 300)
	values = dict(frappe.get_all("Cupping Option", fields=["name", "value"], as_list=True))
	for r in rows:
		r["cup_label"] = values.get(r.cup_quality_label, r.cup_quality_label or "")
		r["cup_meaning"] = cupping.meaning(r.cup_quality)
	years = sorted({y for y in frappe.get_all(DT, pluck="coffee_year", distinct=True) if y}, reverse=True)
	return {"rows": rows, "years": years, "classes": cupping.classes()}


def _as_dict(doc):
	d = {f: doc.get(f) for f in ("name", "docstatus", "outturn_statement", "outturn_no") + TEXT_FIELDS + tuple(SINGLE) + CLASS_FIELDS}
	d["date_cupped"] = str(doc.date_cupped or "")
	for f in MULTI:
		d[f] = [r.option for r in doc.get(f)]
	d["grades"] = [{"grade": r.grade, "cbk_class": r.cbk_class or "", "on_statement": cint(r.on_statement), "meaning": r.meaning or ""}
		for r in doc.grades]
	d["checked_by"] = doc.get("checked_by")
	d["cup_label_warning"] = doc.get("cup_label_warning") or ""
	d["amended_from"] = doc.get("amended_from")
	d["saved"] = not doc.is_new()
	names = {u: frappe.db.get_value("User", u, "full_name") or u for u in (doc.cupped_by, doc.get("checked_by")) if u}
	d["names"] = names
	d["can_submit"] = bool(doc.docstatus == 0 and doc.name and not doc.is_new() and doc.cupped_by != frappe.session.user
		and frappe.has_permission(DT, "submit", doc))
	d["can_write"] = bool(frappe.has_permission(DT, "write", doc if not doc.is_new() else None))
	return d


@frappe.whitelist()
def get_report(name=None, outturn_statement=None):
	"""A saved report, or a new unsaved one prefilled from the statement."""
	if name:
		doc = frappe.get_doc(DT, name)
		doc.check_permission("read")
		return _as_dict(doc)
	if not outturn_statement:
		frappe.throw(_("Pick an outturn statement."))
	frappe.has_permission("Outturn Statement", "read", outturn_statement, throw=True)
	live = frappe.db.get_value(DT, {"outturn_statement": outturn_statement, "docstatus": ["<", 2]}, "name")
	if live:
		return _as_dict(frappe.get_doc(DT, live))
	doc = frappe.new_doc(DT)
	doc.outturn_statement = outturn_statement
	doc.date_cupped = nowdate()
	doc.fill_from_statement()
	doc.fill_grades()
	return _as_dict(doc)


@frappe.whitelist(methods=["POST"])
def save_report(data):
	"""Create or update a draft report from the popup. Returns the saved report."""
	data = json.loads(data) if isinstance(data, str) else (data or {})
	if data.get("name"):
		doc = frappe.get_doc(DT, data["name"])
		if doc.docstatus != 0:
			frappe.throw(_("{0} is already checked and locked. Re-cup it to change it.").format(doc.name))
		doc.check_permission("write")
	else:
		frappe.has_permission(DT, "create", throw=True)
		doc = frappe.new_doc(DT)
		doc.outturn_statement = data.get("outturn_statement")
	for f in TEXT_FIELDS + tuple(SINGLE) + CLASS_FIELDS:
		if f in data:
			doc.set(f, data.get(f) or None)
	for f in MULTI:
		if f in data:
			doc.set(f, [{"option": o} for o in (data.get(f) or []) if o])
	if "grades" in data:
		by = {(g.get("grade") or "").upper(): (g.get("cbk_class") or "").strip() for g in data.get("grades") or []}
		doc.set("grades", [{"grade": g, "cbk_class": c} for g, c in by.items()])
	doc.save()
	return _as_dict(doc)


@frappe.whitelist(methods=["POST"])
def submit_report(name):
	"""'Checked': the checker (not the cupper) submits and locks the report."""
	doc = frappe.get_doc(DT, name)
	doc.check_permission("submit")
	doc.submit()
	return _as_dict(doc)


@frappe.whitelist(methods=["POST"])
def delete_report(name):
	doc = frappe.get_doc(DT, name)
	if doc.docstatus != 0:
		frappe.throw(_("Only a draft report can be deleted. Re-cup a checked one instead."))
	doc.check_permission("delete")
	frappe.delete_doc(DT, name)
	return {"ok": 1}


@frappe.whitelist(methods=["POST"])
def recup(name):
	"""Cancel a checked report and open its amendment as a draft (history is kept)."""
	doc = frappe.get_doc(DT, name)
	if doc.docstatus != 1:
		frappe.throw(_("Only a checked report can be re-cupped."))
	doc.check_permission("cancel")
	doc.cancel()
	new = frappe.copy_doc(doc)
	new.amended_from = doc.name
	new.docstatus = 0
	new.checked_by = None
	new.cupped_by = frappe.session.user
	new.date_cupped = nowdate()
	new.insert()
	return _as_dict(new)


def reports_for_statements(names):
	"""{statement: {name, docstatus}} of the live report per statement, for the journey."""
	if not names:
		return {}
	out = {}
	for r in frappe.get_all(DT, filters={"outturn_statement": ["in", names], "docstatus": ["<", 2]},
			fields=["name", "docstatus", "outturn_statement", "cup_quality"]):
		out[r.outturn_statement] = {"name": r.name, "docstatus": r.docstatus, "cup_quality": r.cup_quality or ""}
	return out


@frappe.whitelist()
def outturns_to_cup(limit=200):
	"""Submitted Normal outturn statements with no live quality report, newest first."""
	frappe.has_permission("Outturn Statement", "read", throw=True)
	have = set(frappe.get_all(DT, filters={"docstatus": ["<", 2]}, pluck="outturn_statement"))
	rows = frappe.get_list("Outturn Statement", filters={"docstatus": 1, "outturn_type": "Normal"},
		fields=["name", "outturn_number", "grower"],
		order_by="creation desc", limit_page_length=cint(limit) or 200)
	return [{"name": r.name, "outturn": r.outturn_number, "grower": r.grower} for r in rows if r.name not in have]
