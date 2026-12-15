# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Estate coffee sales: site settings and permissions the sales contracts need."""

import frappe

ROLE = "Coffee Harvest Manager"
# doctype -> permission types the role needs (all at permlevel 0)
PERMISSIONS = {
	"Sales Order": ("read", "write", "create", "submit", "cancel"),
	"Stock Reservation Entry": ("read", "write", "create", "submit", "cancel"),
	"Delivery Note": ("read", "write", "create", "submit"),
	# a Sales Order reads its customer's details and receivable account as the user saving it
	"Customer": ("read", "select"),
	"Account": ("select",),
	# reserving stock reads the stock balance, which checks Item read
	"Item": ("read", "select"),
	# a truck (Delivery Note) of batched grades makes a Serial and Batch Bundle as the user loading it
	"Serial and Batch Bundle": ("read", "write", "create", "submit"),
	# the Outgrower Coffee Report (on Outturn Statement) is exported to Excel; Frappe offers Export only with this
	"Outturn Statement": ("read", "report", "export"),
}


def after_migrate():
	for step in (ensure_stock_reservation, ensure_permissions):
		try:
			step()
		except Exception:
			frappe.log_error(title=f"upande_coffee sales setup: {step.__name__}")


def ensure_stock_reservation():
	"""Stock reservation on (a held lot is a Stock Reservation Entry). auto_reserve_stock is left alone.
	ERPNext does not allow stock reservation with negative stock: then it is left off and the skip is logged."""
	if frappe.db.get_single_value("Stock Settings", "enable_stock_reservation", cache=False) == 1:
		return
	if frappe.db.get_single_value("Stock Settings", "allow_negative_stock", cache=False):
		frappe.log_error(title="upande_coffee sales setup: stock reservation left off",
			message="Stock Settings allow negative stock, so enable_stock_reservation was not switched on: "
				"held coffee lots need it. Turn negative stock off, then run bench migrate.")
		return
	frappe.db.set_single_value("Stock Settings", "enable_stock_reservation", 1)


def ensure_permissions():
	from frappe.permissions import add_permission, update_permission_property

	if not frappe.db.exists("Role", ROLE):
		return
	for doctype, ptypes in PERMISSIONS.items():
		if not frappe.db.exists("DocType", doctype):
			continue
		if not frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": ROLE, "permlevel": 0, "if_owner": 0}):
			add_permission(doctype, ROLE, 0)
		for ptype in ptypes:
			update_permission_property(doctype, ROLE, 0, ptype, 1)
