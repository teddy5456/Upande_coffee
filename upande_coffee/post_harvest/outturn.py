# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""The outturn number on a coffee Sales Order: {WW}EM{NNNN}.

WW is the season week the coffee was harvested (the order's Harvest Date).
NNNN counts up through the season (Coffee Settings → Outturn Lot Number:
'Every season', the default, or 'Every week') and never repeats a number."""

import re
from datetime import date

import frappe
from frappe import _
from frappe.utils import getdate, nowdate

CODE = "EM"


def _is_internal(customer):
	return bool(customer and frappe.db.get_value("Customer", customer, "is_internal_customer"))


def _batch_day(batch):
	m = re.match(r"CHERRY-(\d{4}-\d{2}-\d{2})$", batch or "")
	if m:
		return getdate(m.group(1))
	d = frappe.db.get_value("Batch", batch, "manufacturing_date") if batch else None
	return getdate(d) if d else None


def oldest_unbooked_day():
	"""The earliest harvest day taken off the tables (submitted Drying
	Assignments) later than the latest harvest date already on an estate
	order; if every day is booked, the newest one. None with no dried coffee."""
	days = sorted({d for d in (_batch_day(b) for b in frappe.get_all("Drying Assignment",
		filters={"docstatus": 1, "batch": ["is", "set"]}, pluck="batch", distinct=True)) if d})
	if not days:
		return None
	booked = frappe.db.sql("""select max(so.custom_harvest_date) from `tabSales Order` so
		join `tabCustomer` c on c.name = so.customer
		where so.docstatus < 2 and c.is_internal_customer = 1 and so.custom_harvest_date is not null""")[0][0]
	if booked:
		later = [d for d in days if d > getdate(booked)]
		return later[0] if later else days[-1]
	return days[0]


def fill_harvest_date(so):
	if not so.get("custom_harvest_date"):
		if _is_internal(so.customer):
			so.custom_harvest_date = oldest_unbooked_day() or getdate(so.get("transaction_date") or nowdate())
		else:
			frappe.throw(_("Enter the Harvest Date (Coffee tab): it gives the outturn number its week."))
	if so.get("transaction_date") and getdate(so.custom_harvest_date) > getdate(so.transaction_date):
		frappe.throw(_("The Harvest Date ({0}) cannot be after the order date ({1}).").format(
			frappe.format(so.custom_harvest_date, "Date"), frappe.format(so.transaction_date, "Date")))


def next_number(harvest_date, order_date=None, lock=True):
	"""lock=True (saving an order): one Coffee Settings row is locked so two
	orders can't take the same number, without locking a range of Sales Orders."""
	from upande_coffee.selling_hooks import _harvest_week, _season_origin

	if lock:
		q = """select value from `tabSingles` where doctype = 'Coffee Settings'
			and field = 'outturn_lot_resets' for update"""
		if not frappe.db.sql(q):  # a Single's field has no row until it is saved
			frappe.db.set_single_value("Coffee Settings", "outturn_lot_resets", "Every season")
			frappe.db.sql(q)
	week = _harvest_week(harvest_date)
	prefix = f"{week:02d}{CODE}"
	per_week = (frappe.db.get_single_value("Coffee Settings", "outturn_lot_resets") or "Every season") == "Every week"
	# "_" is LIKE's one-character wildcard here on purpose: 2 week digits, EM, 4 lot digits
	pattern = prefix + "____" if per_week else f"__{CODE}____"
	since = _season_origin(order_date or harvest_date)
	numbers = frappe.db.sql_list(
		"""select custom_outturn_number from `tabSales Order`
		where custom_outturn_number like %s and transaction_date >= %s""",
		(pattern, since),
	)
	last = 0
	for n in numbers:
		tail = (n or "")[-4:]
		if len(n or "") == 8 and tail.isdigit():
			last = max(last, int(tail))
	# the counter is per season (or week), but the number is unique for all
	# time: skip one an earlier season already used (e.g. 01EM0001 every year)
	nxt = last + 1
	while frappe.db.exists("Sales Order", {"custom_outturn_number": f"{prefix}{nxt:04d}"}):
		nxt += 1
	return f"{prefix}{nxt:04d}"


@frappe.whitelist()
def preview(harvest_date=None, transaction_date=None, customer=None):
	"""What a new coffee order would get: its harvest date and outturn number."""
	from upande_coffee.api.post_harvest import ROLES

	if not ROLES & set(frappe.get_roles()) and not frappe.has_permission("Sales Order", "create"):
		frappe.throw(_("Not permitted."), frappe.PermissionError)
	transaction_date = transaction_date or nowdate()
	if not harvest_date and (not customer or _is_internal(customer)):
		harvest_date = oldest_unbooked_day()
	if not harvest_date:
		return {"harvest_date": None, "week": None, "number": None}
	from upande_coffee.selling_hooks import _harvest_week

	return {"harvest_date": str(getdate(harvest_date)), "week": _harvest_week(harvest_date),
		"number": next_number(harvest_date, transaction_date, lock=False)}
