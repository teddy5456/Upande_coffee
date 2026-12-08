# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Anaerobic containers: a day's cherry is moved from the wet mill into a
container (its own warehouse), ferments, and is later emptied onto the tables
by a Drying Assignment with route Anaerobic, which takes it from here.

Fill containers before that day's wet mill assignment is saved: the wet mill
assignment takes all of the batch's cherry still in the wet mill."""

import frappe
from frappe import _
from frappe.utils import flt, getdate, today

from upande_coffee.stock import apply_coffee_defaults

GROUP = "Anaerobic Containers"
FILL_ROLES = {"System Manager", "Coffee Harvest Manager", "Coffee Harvest User", "Coffee Clerk"}


def _settings():
	return frappe.get_cached_doc("Coffee Settings")


def _batch_qty(batch, warehouse):
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	return flt(get_batch_qty(batch_no=batch, warehouse=warehouse))


def ensure_group():
	"""after_migrate: the group warehouse the containers sit under."""
	try:
		wet_name = _settings().wet_mill_warehouse
		if not wet_name:
			return None
		wet = frappe.get_doc("Warehouse", wet_name)
		abbr = frappe.get_cached_value("Company", wet.company, "abbr")
		name = f"{GROUP} - {abbr}"
		if frappe.db.exists("Warehouse", name) and not frappe.db.get_value("Warehouse", name, "is_group"):
			frappe.log_error(title=f"Coffee: {name} exists but is not a group warehouse")
			return None
		if not frappe.db.exists("Warehouse", name):
			doc = frappe.get_doc({"doctype": "Warehouse", "warehouse_name": GROUP, "company": wet.company,
				"parent_warehouse": wet.parent_warehouse, "is_group": 1})
			_copy_custom(wet, doc)
			doc.insert(ignore_permissions=True)
		return name
	except Exception:
		frappe.log_error(title="Coffee: could not create the anaerobic containers warehouse")
		return None


def _copy_custom(src, doc):
	# the stock account and site custom fields (e.g. a mandatory Farm) follow the wet mill's
	if src.get("account") and not doc.get("account"):
		doc.account = src.account
	for df in frappe.get_meta("Warehouse").fields:
		if df.fieldname.startswith("custom_") and src.get(df.fieldname) and not doc.get(df.fieldname):
			doc.set(df.fieldname, src.get(df.fieldname))


def make_warehouse(container_name):
	group = ensure_group()
	if not group:
		frappe.throw(_("Set the Wet Mill Warehouse in Coffee Settings first."))
	wet = frappe.get_doc("Warehouse", _settings().wet_mill_warehouse)
	abbr = frappe.get_cached_value("Company", wet.company, "abbr")
	name = f"{container_name} - {abbr}"
	if not frappe.db.exists("Warehouse", name):
		doc = frappe.get_doc({"doctype": "Warehouse", "warehouse_name": container_name, "company": wet.company,
			"parent_warehouse": group})
		_copy_custom(wet, doc)
		doc.insert(ignore_permissions=True)
		# ERPNext caches warehouse -> account for the request; a new warehouse is not in it
		frappe.flags.pop("warehouse_account_map", None)
	return name


@frappe.whitelist()
def fill(container, batch, kg, posting_date=None):
	"""Move kg of a day's cherry batch from the wet mill into the container."""
	if not FILL_ROLES & set(frappe.get_roles()):
		frappe.throw(_("Not permitted to fill anaerobic containers."), frappe.PermissionError)
	c = frappe.get_doc("Anaerobic Container", container)
	if not c.active:
		frappe.throw(_("{0} is not in use.").format(c.name))
	kg = flt(kg, 3)
	if kg <= 0:
		frappe.throw(_("Enter the cherry kg."))
	if c.current_batch and c.current_batch != batch and flt(c.cherry_kg) > 0:
		frappe.throw(_("{0} still holds {1} kg of {2}. Empty it onto the tables first.").format(
			c.name, flt(c.cherry_kg, 1), c.current_batch))
	s = _settings()
	left = _batch_qty(batch, s.wet_mill_warehouse)
	if kg > left + 0.001:
		frappe.throw(_("Only {0} kg of {1} is left in the wet mill.").format(flt(left, 1), batch))
	if flt(c.capacity_kg) and flt(c.cherry_kg) + kg > flt(c.capacity_kg) + 0.001:
		frappe.throw(_("{0} has room for {1} kg.").format(c.name, flt(c.capacity_kg - flt(c.cherry_kg), 1)))
	se = frappe.new_doc("Stock Entry")
	se.stock_entry_type = "Material Transfer"
	se.company = frappe.db.get_value("Warehouse", s.wet_mill_warehouse, "company")
	se.posting_date = getdate(posting_date or today())
	se.set_posting_time = 1
	se.posting_time = "12:30:00"  # after that day's pickups (12:00), before the tables are loaded (13:00)
	se.remarks = _("Anaerobic container {0}: {1} kg of {2}").format(c.name, kg, batch)
	se.append("items", {"item_code": s.cherry_item, "qty": kg, "uom": "Kilogram", "batch_no": batch,
		"use_serial_batch_fields": 1, "s_warehouse": s.wet_mill_warehouse, "t_warehouse": c.warehouse,
		"allow_zero_valuation_rate": 1})
	apply_coffee_defaults(se)
	se.insert(ignore_permissions=True)
	se.submit()
	frappe.db.set_value("Anaerobic Container", c.name, "filled_on", se.posting_date, update_modified=False)
	refresh(c.name)
	return se.name


def refresh(container):
	if not container or not frappe.db.exists("Anaerobic Container", container):
		return
	c = frappe.db.get_value("Anaerobic Container", container, ["warehouse", "current_batch"], as_dict=True)
	s = _settings()
	kg = flt(frappe.db.get_value("Bin", {"item_code": s.cherry_item, "warehouse": c.warehouse}, "actual_qty"), 3)
	batch = c.current_batch
	if kg <= 0.001:
		kg, batch = 0, None
	elif not batch or _batch_qty(batch, c.warehouse) <= 0:
		last = frappe.db.sql("""select sbe.batch_no from `tabStock Ledger Entry` sle
			join `tabSerial and Batch Entry` sbe on sbe.parent = sle.serial_and_batch_bundle
			where sle.warehouse = %s and sle.item_code = %s and sle.is_cancelled = 0 and sle.actual_qty > 0
			order by sle.posting_date desc, sle.creation desc limit 1""", (c.warehouse, s.cherry_item))
		batch = last[0][0] if last else None
	frappe.db.set_value("Anaerobic Container", container, {"cherry_kg": kg, "current_batch": batch},
		update_modified=False)
