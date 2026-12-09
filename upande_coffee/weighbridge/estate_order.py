# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""One internal (estate) Sales Order per ISO week: the outturn that estate
bins -> dry mill trips are received against."""

import frappe
from frappe import _
from frappe.utils import getdate


def week_order(posting_date):
	"""Name of the estate Sales Order for the ISO week of posting_date; made
	and submitted when missing."""
	s = frappe.get_cached_doc("Coffee Settings")
	if not (s.get("estate_customer") and s.get("estate_order_item")):
		frappe.throw(_("Set Estate Customer and Estate Order Item in Coffee Settings → Weighbridge"))

	d = getdate(posting_date)
	iso = d.isocalendar()
	key = f"{iso[0]}-W{iso[1]:02d}"

	# Serialise concurrent callers so two tickets in one push make one order.
	frappe.db.sql("select name from tabCustomer where name=%s for update", s.estate_customer)
	name = frappe.db.get_value("Sales Order", {"custom_estate_week": key, "docstatus": ["<", 2]})
	if name:
		return name

	company = frappe.db.get_value("Customer", s.estate_customer, "represents_company")
	so = frappe.get_doc({
		"doctype": "Sales Order", "customer": s.estate_customer, "company": company,
		"transaction_date": d, "delivery_date": d, "custom_estate_week": key,
		"items": [{"item_code": s.estate_order_item, "qty": 1, "rate": 0,
			"warehouse": s.milled_store_warehouse}],
	})
	so.flags.ignore_mandatory = True
	# The Sales Order hook only stamps Endebess business-unit orders (a field not
	# on every site); stamp here too. Idempotent, so the hook then does nothing.
	from upande_coffee.selling_hooks import _assign_outturn_number

	_assign_outturn_number(so)
	so.insert()
	so.submit()
	return so.name
