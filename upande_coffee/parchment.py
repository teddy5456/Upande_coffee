# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Parchment types: which stock item each one is, and the factors the factory's
monthly stocks sheet ("Coffee Summary") uses.

Every stage after pulping keeps parchment by type (P1, P2, P3, PL, Mbuni,
Naturals): on the tables, in the bins, at the dry mill. A single generic
parchment item could not be counted against the factory's per-type bin counts,
so each Parchment Type names its own Item (Coffee Parchment-P1 ...).
"""

import frappe
from frappe import _
from frappe.utils import flt

# The stocks sheet's own conversions (Coffee Summary 2026/27, DEC tab):
#   tables kg  = debes / 5 * 50 (P1, P2, Mbuni), / 4 * 40 (P3), / 5.3 * 30 (PL),
#                / 500 * 100 / 45 * 1000 (Naturals)
#   appx clean = parchment kg * 0.8 (P1, P2), 0.65 (P3), 0.5 (PL, Mbuni, Naturals)
SHEET_DEFAULTS = {
	"P1": {"kg_per_debe": 10, "clean_factor": 0.8},
	"P2": {"kg_per_debe": 10, "clean_factor": 0.8},
	"P3": {"kg_per_debe": 10, "clean_factor": 0.65},
	"PL": {"kg_per_debe": round(30 / 5.3, 6), "clean_factor": 0.5, "drying_coffee_type": "P-Lite"},
	"Mbuni": {"kg_per_debe": 10, "clean_factor": 0.5},
	"Naturals": {"kg_per_debe": round(1000 / 225, 6), "clean_factor": 0.5},
	# not on the sheet yet: dried like Naturals until the factory says otherwise
	"Anaerobic": {"kg_per_debe": round(1000 / 225, 6), "clean_factor": 0.5, "drying_coffee_type": "Anaerobic"},
}


def _types():
	cache = getattr(frappe.local, "_coffee_parchment_types", None)
	if cache is None:
		cache = {
			p.name: p
			for p in frappe.get_all(
				"Parchment Type", fields=["name", "item", "drying_coffee_type", "kg_per_debe", "clean_factor"]
			)
		}
		frappe.local._coffee_parchment_types = cache
	return cache


def clear_cache(doc=None, method=None):
	frappe.local._coffee_parchment_types = None


def parchment_type_for(coffee_type, throw=True):
	"""Parchment Type for a coffee type as written on the drying tables
	(Drying Table Entry.coffee_type: P1 ... P-Lite ... Naturals)."""
	if not coffee_type:
		return None
	types = _types()
	if coffee_type in types:
		return coffee_type
	for p in types.values():
		aliases = [a.strip() for a in (p.drying_coffee_type or "").split(",") if a.strip()]
		if coffee_type in aliases:
			return p.name
	if throw:
		frappe.throw(
			_("Coffee type {0} has no Parchment Type. Create one (or add {0} to a Parchment Type's "
				"'Coffee Type on Drying Tables') so its parchment can be stocked.").format(coffee_type)
		)
	return None


def item_for_type(ptype):
	"""Stock item for a Parchment Type: its Item link, else an item named
	'Coffee Parchment-<type>', else the Coffee Settings parchment item."""
	p = _types().get(ptype) if ptype else None
	if p and p.item:
		return p.item
	if ptype and frappe.db.exists("Item", f"Coffee Parchment-{ptype}"):
		return f"Coffee Parchment-{ptype}"
	return frappe.get_cached_doc("Coffee Settings").parchment_item


def item_for(value):
	"""Stock item for anything a coffee document calls a parchment type: a
	Parchment Type name, a drying-table coffee type, or already an Item."""
	if not value:
		return frappe.get_cached_doc("Coffee Settings").parchment_item
	ptype = parchment_type_for(value, throw=False)
	if ptype:
		return item_for_type(ptype)
	if frappe.db.exists("Item", value):
		return value
	return frappe.get_cached_doc("Coffee Settings").parchment_item


def kg_per_debe(ptype):
	p = _types().get(ptype)
	value = flt(p.kg_per_debe) if p else 0
	if value <= 0:
		value = SHEET_DEFAULTS.get(ptype, {}).get("kg_per_debe", 0)
	if value <= 0:
		frappe.throw(_("Set 'Kg per Debe' on Parchment Type {0}.").format(ptype))
	return value


def clean_factor(ptype):
	p = _types().get(ptype)
	return flt(p.clean_factor) if p and p.clean_factor else SHEET_DEFAULTS.get(ptype, {}).get("clean_factor", 0)


def type_items():
	"""{item_code: parchment type} for every parchment type, plus the legacy
	generic item (so old stock still shows up until it is reconciled away)."""
	out = {}
	for name in _types():
		out.setdefault(item_for_type(name), name)
	legacy = frappe.get_cached_doc("Coffee Settings").parchment_item
	if legacy:
		out.setdefault(legacy, "Parchment (ungraded)")
	return out


def bin_warehouses(company=None):
	prefix = (frappe.get_cached_doc("Coffee Settings").get("bin_warehouse_prefix") or "BIN").strip()
	filters = {"name": ["like", f"{prefix} %"], "is_group": 0, "disabled": 0}
	if company:
		filters["company"] = company
	return frappe.get_all("Warehouse", filters=filters, pluck="name", order_by="name asc")


def setup_parchment_types():
	"""after_migrate: link each Parchment Type to its Coffee Parchment-<type>
	item and fill the sheet factors -- blanks only, never overwriting what ops
	have set -- and make sure the drying tables warehouse exists."""
	try:
		_ensure_type_items()
	except Exception:
		frappe.log_error(title="Coffee: could not create a parchment item")
	for name in frappe.get_all("Parchment Type", pluck="name"):
		defaults = SHEET_DEFAULTS.get(name, {})
		row = frappe.db.get_value(
			"Parchment Type", name, ["item", "kg_per_debe", "clean_factor", "drying_coffee_type"], as_dict=True
		)
		updates = {}
		if not row.item and frappe.db.exists("Item", f"Coffee Parchment-{name}"):
			updates["item"] = f"Coffee Parchment-{name}"
		for field in ("kg_per_debe", "clean_factor", "drying_coffee_type"):
			if field in defaults and not row.get(field):
				updates[field] = defaults[field]
		if updates:
			frappe.db.set_value("Parchment Type", name, updates, update_modified=False)
	clear_cache()
	try:
		_ensure_tables_warehouse()
	except Exception:
		# never fail a migrate over this; set the warehouse in Coffee Settings by hand
		frappe.log_error(title="Coffee: could not create the drying tables warehouse")


def _ensure_type_items():
	"""A Parchment Type added later (Anaerobic) gets its Coffee Parchment-<type>
	item, made like the Naturals item."""
	model = frappe.db.get_value("Item", "Coffee Parchment-Naturals",
		["item_group", "stock_uom", "is_stock_item", "has_batch_no", "valuation_method"], as_dict=True)
	if not model:
		return
	for name in frappe.get_all("Parchment Type", pluck="name"):
		code = f"Coffee Parchment-{name}"
		if frappe.db.exists("Item", code):
			continue
		if name not in SHEET_DEFAULTS:
			continue  # only the factory's own types get an item made for them
		frappe.get_doc({"doctype": "Item", "item_code": code, "item_name": code,
			"description": _("{0} parchment").format(name), **model}).insert(ignore_permissions=True)


def _ensure_tables_warehouse():
	settings = frappe.get_single("Coffee Settings")
	if settings.get("drying_tables_warehouse") or not settings.wet_mill_warehouse:
		return
	wet = frappe.get_doc("Warehouse", settings.wet_mill_warehouse)
	name = f"Coffee Drying Tables - {frappe.get_cached_value('Company', wet.company, 'abbr')}"
	if not frappe.db.exists("Warehouse", name):
		doc = frappe.get_doc(
			{
				"doctype": "Warehouse",
				"warehouse_name": "Coffee Drying Tables",
				"company": wet.company,
				"parent_warehouse": wet.parent_warehouse,
			}
		)
		# site custom fields (e.g. a mandatory Farm) follow the wet mill's
		for df in frappe.get_meta("Warehouse").fields:
			if df.fieldname.startswith("custom_") and wet.get(df.fieldname) and not doc.get(df.fieldname):
				doc.set(df.fieldname, wet.get(df.fieldname))
		doc.insert(ignore_permissions=True)
	frappe.db.set_single_value("Coffee Settings", "drying_tables_warehouse", name)
