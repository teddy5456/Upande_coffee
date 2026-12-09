# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""One internal (estate) Sales Order per ISO week: the outturn that estate
bins -> dry mill trips are received against."""

import frappe
from frappe import _
from frappe.utils import getdate


def week_key(posting_date):
	"""ISO year and week of a date as "YYYY-Www"."""
	iso = getdate(posting_date).isocalendar()
	return f"{iso[0]}-W{iso[1]:02d}"


def week_order(posting_date):
	"""Name of the estate Sales Order for the ISO week of posting_date; made
	and submitted when missing."""
	get = frappe.db.get_single_value
	customer, item = get("Coffee Settings", "estate_customer"), get("Coffee Settings", "estate_order_item")
	if not (customer and item):
		frappe.throw(_("Set Estate Customer and Estate Order Item in Coffee Settings → Weighbridge"))

	d = getdate(posting_date)
	key = week_key(d)

	# The customer lock serialises concurrent callers; the lookup must also be a
	# locking read, because a plain read under REPEATABLE READ uses a snapshot
	# that may predate the order the lock-holder just committed.
	frappe.db.sql("select name from tabCustomer where name=%s for update", customer)
	name = frappe.db.get_value("Sales Order", {"custom_estate_week": key, "docstatus": ["<", 2]}, for_update=True)
	if name:
		return name

	company = frappe.db.get_value("Customer", customer, "represents_company")
	so = frappe.get_doc({
		"doctype": "Sales Order", "customer": customer, "company": company,
		"transaction_date": d, "delivery_date": d, "custom_estate_week": key,
		"items": [{"item_code": item, "qty": 1, "rate": 0,
			"warehouse": get("Coffee Settings", "milled_store_warehouse")}],
	})
	so.flags.ignore_mandatory = True
	# The Sales Order hook only stamps Endebess business-unit orders (a field not
	# on every site); stamp here too. Idempotent, so the hook then does nothing.
	from upande_coffee.selling_hooks import _assign_outturn_number

	_assign_outturn_number(so)
	so.insert()
	so.submit()
	return so.name
