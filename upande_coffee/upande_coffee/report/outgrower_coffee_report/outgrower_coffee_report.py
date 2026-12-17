# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Outgrowers grade-out: one row per outgrower outturn milled at the mill.

Weights, milling loss, clean kg per grade, the charges billed on the outturn's
charges note (milling, handling, export bags, transport, VAT) and its invoice,
with a subtotal per grower and a total for all outgrowers. Built to export to
Excel from the report view, like the mill's GRADEOUT sheet. Estate (Endebess)
outturns are left out."""

import re

import frappe
from frappe import _
from frappe.utils import flt

GRADE_ORDER = ["AA", "AB", "TT", "PB", "C", "T", "E", "HE", "MH", "ML", "SB", "UG", "UG1", "UG2", "UG3"]
CHARGES = [("milling", "Milling"), ("handling", "Handling"), ("export_bags", "Bag Charge"),
	("transport", "Transport"), ("other_charges", "Other"), ("vat", "VAT")]


def execute(filters=None):
	filters = frappe._dict(filters or {})
	outturns = get_outturns(filters)
	grades = grade_columns(outturns)
	return get_columns(grades), build_rows(outturns, grades)


def short_grade(grade):
	"""'Coffee Grade AA' / 'Coffee Grade AA-OG' -> 'AA'."""
	g = re.sub(r"(?i)^coffee\s+grade\s+", "", (grade or "").strip())
	suffix = frappe.get_cached_doc("Coffee Settings").get("endebess_og_suffix") or "-OG"
	if suffix and g.upper().endswith(suffix.upper()):
		g = g[: -len(suffix)]
	return g.strip().upper() or (grade or "")


def grade_columns(outturns):
	seen = {g for o in outturns for g in o.grades}
	return [g for g in GRADE_ORDER if g in seen] + sorted(seen - set(GRADE_ORDER))


def get_outturns(filters):
	from upande_coffee.ownership import internal_customers, is_outgrower_outturn

	cond, params = ["os.docstatus = 1"], {}
	if filters.get("from_date"):
		cond.append("DATE(os.creation) >= %(from_date)s")
		params["from_date"] = filters.from_date
	if filters.get("to_date"):
		cond.append("DATE(os.creation) <= %(to_date)s")
		params["to_date"] = filters.to_date
	if filters.get("grower"):
		cond.append("os.grower LIKE %(grower)s")
		params["grower"] = f"%{filters.grower.strip()}%"
	if filters.get("outturn"):
		cond.append("os.name LIKE %(outturn)s")
		params["outturn"] = f"%{filters.outturn.strip()}%"

	rows = frappe.db.sql(
		f"""SELECT os.name, TRIM(os.grower) AS grower, DATE(os.creation) AS milled, os.outturn_type,
			os.custom_source_sales_order AS sales_order, os.parchment_weight, os.bag_weight, os.initial_weight, os.output_weight,
			os.linked_delivery_note, os.transport_expenses
		FROM `tabOutturn Statement` os WHERE {' AND '.join(cond)}
		ORDER BY TRIM(os.grower), DATE(os.creation), os.name""",
		params, as_dict=True,
	)
	internal = internal_customers()
	out = []
	for r in rows:
		doc = frappe.get_doc("Outturn Statement", r.name)
		if not is_outgrower_outturn(doc, internal):
			continue
		r.grades, r.bag_count = {}, 0
		for g in doc.table_cyvh:
			code = short_grade(g.grade or g.item_code)
			r.grades[code] = r.grades.get(code, 0) + flt(g.net_weight)
			r.bag_count += (g.no_of_bags or 0) + (1 if (g.no_of_pockets or 0) > 0 else 0)
		orders = [c.sales_order for c in doc.component_bookings if c.sales_order] \
			if doc.outturn_type == "Super Outturn" else [r.sales_order] if r.sales_order else []
		r.mill_class = parchment_class(orders)
		if filters.get("mill_class") and filters.mill_class.upper() not in r.mill_class.upper().split("/"):
			continue
		r.update(charges(r.linked_delivery_note))
		r.basis = _("Charges Note") if r.note_status in (_("Draft"), _("Submitted")) else ""
		if not r.basis:
			est = worked_out(r)
			if est:
				r.update(est)
				r.note_status = _("Not Created (worked out)") if r.note_status == _("Not Created") else r.note_status
				r.basis = _("Worked Out")
		out.append(r)
	return out


def parchment_class(orders):
	"""P1 / P2 / P3 / PL / MBUNI the grower delivered: what arrived on the
	booking's intakes, else what the booking expected."""
	if not orders:
		return ""
	types = frappe.db.sql_list(
		"""SELECT DISTINCT i.parchment_type FROM `tabCoffee Intake Item` i
		JOIN `tabCoffee Intake` c ON c.name = i.parent
		WHERE c.sales_order IN %(o)s AND c.docstatus = 1 AND IFNULL(i.parchment_type, '') != ''""",
		{"o": orders},
	) or frappe.get_all("Endebess Parchment Type", filters={"parent": ["in", orders], "parenttype": "Sales Order"},
		pluck="parchment_type", distinct=True)
	return "/".join(sorted({re.sub(r"(?i)^coffee\s+parchment[-\s]*", "", t).upper() for t in types if t}))


def charges(dn_name):
	"""The charges note's lines sorted into milling / handling / export bags /
	transport, plus its VAT, total, currency and the invoice made from it."""
	blank = {"note_status": _("Not Created"), "currency": None, "charges_total": None, "sales_invoice": None,
		"invoice_status": _("Not Created"), **{k: None for k, _l in CHARGES}}
	if not dn_name:
		return blank
	dn = frappe.db.get_value("Delivery Note", dn_name,
		["docstatus", "currency", "grand_total", "total_taxes_and_charges"], as_dict=True)
	if not dn:
		return blank
	s = frappe.get_cached_doc("Coffee Settings")
	kind = {s.endebess_milling_item: "milling", s.endebess_handling_item: "handling",
		s.endebess_transport_item: "transport"}
	bag_items = set(frappe.get_all("Item", filters={"item_name": "Coffee Jute Bags"}, pluck="name"))
	res = {**blank, "note_status": {0: _("Draft"), 1: _("Submitted"), 2: _("Cancelled")}.get(dn.docstatus),
		"currency": dn.currency, "charges_total": dn.grand_total, "vat": dn.total_taxes_and_charges or None}
	for it in frappe.get_all("Delivery Note Item", filters={"parent": dn_name}, fields=["item_code", "amount"]):
		key = kind.get(it.item_code) or ("export_bags" if it.item_code in bag_items else "other_charges")
		res[key] = flt(res[key]) + flt(it.amount)
	si = frappe.db.sql(
		"""SELECT si.name, si.docstatus FROM `tabSales Invoice Item` sii
		JOIN `tabSales Invoice` si ON si.name = sii.parent
		WHERE sii.delivery_note = %s AND si.docstatus < 2 ORDER BY si.docstatus DESC LIMIT 1""",
		dn_name, as_dict=True,
	)
	if si:
		res["sales_invoice"] = si[0].name
		res["invoice_status"] = _("Submitted") if si[0].docstatus == 1 else _("Draft")
	return res


def _so_rate(items, code, word):
	"""The booking's rate for a charge: same item, else one whose name mentions it
	(as the charges note picks it)."""
	for i in items:
		if code and i.item_code == code and flt(i.rate) > 0:
			return flt(i.rate)
	for i in items:
		if word in f"{i.item_name or ''} {i.item_code or ''}".lower() and flt(i.rate) > 0:
			return flt(i.rate)
	return None


def worked_out(o):
	"""What the charges note would bill for an outturn that has none yet, worked out
	the way make_charges_note does: the booking's rates, else the Coffee Settings
	price list (converted into the booking's currency by its own milling rate);
	handling on the kg received, bags + VAT 16%, transport when asked for."""
	if not o.sales_order:
		return {}
	s = frappe.get_cached_doc("Coffee Settings")
	so = frappe.db.get_value("Sales Order", o.sales_order, ["currency", "custom_transport_expenses"], as_dict=True)
	if not so:
		return {}
	items = frappe.get_all("Sales Order Item", filters={"parent": o.sales_order}, fields=["item_code", "item_name", "rate"])
	plist = s.get("endebess_price_list")
	prices = dict(frappe.get_all("Item Price", filters={"price_list": plist, "selling": 1},
		fields=["item_code", "price_list_rate"], as_list=True)) if plist else {}
	plist_cur = frappe.db.get_value("Price List", plist, "currency") if plist else None
	fx = 1
	if plist_cur and so.currency != plist_cur:
		own, base = _so_rate(items, s.endebess_milling_item, "milling"), flt(prices.get(s.endebess_milling_item))
		fx = own / base if own and base else None

	def rate(code, word):
		r = _so_rate(items, code, word) if word != "bag" else None
		return r or (flt(prices.get(code)) * fx if fx and prices.get(code) else 0)

	bag_kg = flt(s.get("bag_weight_kg")) or 60
	arrived = flt(frappe.db.sql(
		"""SELECT COALESCE(SUM(CASE WHEN i.net_kg > 0 THEN i.net_kg ELSE i.qty_kg END), 0) FROM `tabCoffee Intake Item` i
		JOIN `tabCoffee Intake` c ON c.name = i.parent WHERE c.sales_order = %s AND c.docstatus = 1""",
		o.sales_order)[0][0]) or flt(o.parchment_weight)
	res = {"currency": so.currency,
		"milling": flt(flt(o.parchment_weight) / 1000 * rate(s.endebess_milling_item, "milling"), 2),
		"handling": flt(arrived / bag_kg * rate(s.endebess_handling_item, "handling"), 2)}
	bag_item = frappe.db.get_value("Item", {"item_name": "Coffee Jute Bags", "disabled": 0}, "name")
	if bag_item and o.bag_count:
		res["export_bags"] = flt(o.bag_count * rate(bag_item, "bag"), 2)
		res["vat"] = flt(res["export_bags"] * 0.16, 2)
	if so.custom_transport_expenses or o.transport_expenses:
		res["transport"] = flt(flt(o.output_weight) / bag_kg * rate(s.endebess_transport_item, "transport"), 2)
	res["charges_total"] = flt(sum(flt(res.get(k)) for k in ("milling", "handling", "export_bags", "transport", "vat")), 2)
	return res


MONEY = ["charges_total"] + [k for k, _l in CHARGES]
NUM = ["export_bags_count", "parchment_weight", "empty_bags_kg", "net_parchment", "output_weight", "charges_total"] + [k for k, _l in CHARGES]


def _row(o, grades):
	row = {"grower": o.grower, "mill_class": o.mill_class, "outturn": o.name, "milled": o.milled,
		"export_bags_count": o.bag_count, "parchment_weight": o.parchment_weight,
		"empty_bags_kg": flt(o.parchment_weight) - net_parchment(o), "net_parchment": net_parchment(o),
		"output_weight": o.output_weight, "milling_loss": loss(net_parchment(o), o.output_weight), "linked_delivery_note": o.linked_delivery_note,
		"note_status": o.note_status, "sales_invoice": o.sales_invoice, "invoice_status": o.invoice_status,
		"currency": o.currency, "basis": o.basis}
	for k, _l in CHARGES:
		row[k] = o.get(k)
	row["charges_total"] = o.charges_total
	for g in grades:
		row[_gkey(g)] = o.grades.get(g) or None
	return row


def _sum(rows, grades, label):
	s = {"grower": label, "is_total": 1}
	for k in NUM + [_gkey(g) for g in grades]:
		vals = [r.get(k) for r in rows if r.get(k) is not None]
		s[k] = sum(flt(v) for v in vals) if vals else None
	s["milling_loss"] = loss(s.get("net_parchment"), s.get("output_weight"))
	cur = {r.get("currency") for r in rows if r.get("currency")}
	s["currency"] = cur.pop() if len(cur) == 1 else None
	if len(cur) > 1:  # never add KES to USD
		for k in MONEY:
			s[k] = None
		s["currency"] = _("Mixed")
	return s


def build_rows(outturns, grades):
	groups = {}
	for o in outturns:
		groups.setdefault((o.grower or "").strip().lower(), []).append(o)
	data, plain = [], []
	for key in sorted(groups):
		rows = [_row(o, grades) for o in groups[key]]
		plain += rows
		data += rows
		if len(rows) > 1:
			data.append(_sum(rows, grades, _("{0} subtotal").format(groups[key][0].grower)))
	if plain:
		data.append(_sum(plain, grades, _("All outgrowers")))
		curs = sorted({r["currency"] for r in plain if r.get("currency")})
		if len(curs) > 1:
			for cur in curs:
				t = _sum([r for r in plain if r.get("currency") == cur], grades, _("Charges in {0}").format(cur))
				data.append({k: v for k, v in t.items() if k in MONEY or k in ("grower", "currency", "is_total")})
	return data


def net_parchment(o):
	"""Parchment that went into the huller: received weight less the empty bags (the outturn's
	input weight), as the outturn's own milling loss and the mill sheet's NET use."""
	return flt(o.initial_weight) or flt(o.parchment_weight)


def loss(parchment, clean):
	return flt((flt(parchment) - flt(clean)) / flt(parchment) * 100, 2) if flt(parchment) else None


def _gkey(g):
	return "g_" + re.sub(r"[^a-z0-9]+", "_", g.lower())


def get_columns(grades):
	cols = [
		{"label": _("Grower"), "fieldname": "grower", "fieldtype": "Data", "width": 190},
		{"label": _("Class"), "fieldname": "mill_class", "fieldtype": "Data", "width": 80},
		{"label": _("Outturn"), "fieldname": "outturn", "fieldtype": "Link", "options": "Outturn Statement", "width": 110},
		{"label": _("Milled"), "fieldname": "milled", "fieldtype": "Date", "width": 95},
		{"label": _("Export Bags"), "fieldname": "export_bags_count", "fieldtype": "Int", "width": 90},
		{"label": _("Received (kg)"), "fieldname": "parchment_weight", "fieldtype": "Float", "precision": 0, "width": 105},
		{"label": _("Empty Bags (kg)"), "fieldname": "empty_bags_kg", "fieldtype": "Float", "precision": 0, "width": 110},
		{"label": _("Input to Mill (kg)"), "fieldname": "net_parchment", "fieldtype": "Float", "precision": 0, "width": 120},
		{"label": _("Clean (kg)"), "fieldname": "output_weight", "fieldtype": "Float", "precision": 0, "width": 100},
		{"label": _("Milling Loss %"), "fieldname": "milling_loss", "fieldtype": "Percent", "width": 100},
	]
	cols += [{"label": _("{0} (kg)").format(g), "fieldname": _gkey(g), "fieldtype": "Float", "precision": 0, "width": 80}
		for g in grades]
	cols += [{"label": _(label), "fieldname": k, "fieldtype": "Float", "precision": 2, "width": 95} for k, label in CHARGES]
	cols += [
		{"label": _("Charges Total"), "fieldname": "charges_total", "fieldtype": "Float", "precision": 2, "width": 110},
		{"label": _("Currency"), "fieldname": "currency", "fieldtype": "Data", "width": 75},
		{"label": _("Charges From"), "fieldname": "basis", "fieldtype": "Data", "width": 110},
		{"label": _("Charges Note"), "fieldname": "linked_delivery_note", "fieldtype": "Link", "options": "Delivery Note", "width": 150},
		{"label": _("Note Status"), "fieldname": "note_status", "fieldtype": "Data", "width": 100},
		{"label": _("Sales Invoice"), "fieldname": "sales_invoice", "fieldtype": "Link", "options": "Sales Invoice", "width": 150},
		{"label": _("Invoice Status"), "fieldname": "invoice_status", "fieldtype": "Data", "width": 105},
	]
	return cols
