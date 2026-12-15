# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Delivery Note extension (hooks.extend_doctype_class): ERPNext's reserved-batch check, made fair for coffee trucks.

ERPNext's StockController.validate_reserved_batches (after the stock ledger posts) compares each note row with every
reservation of the same item in the note's batches, and refuses the row when that reservation belongs to another
order and the row's qty >= that batch's stock, without asking whether the reserved batch is the row's own batch or
whether the other order still gets its kg. A contract truck of one grade from two rounds (two orders) then
"conflicts" with itself, and a truck taking its own share of a lot held by two contracts is refused.
For notes with coffee lot rows (custom_outturn_number) a row is refused only when the stock left in one of its own
batches after this note is less than what other orders still hold on that batch. Every other note runs
ERPNext's method unchanged."""

import frappe
from frappe import _
from frappe.utils import flt


class CoffeeDeliveryNote:
	def validate_reserved_batches(self):
		if not any(item.get("custom_outturn_number") for item in self.items):
			return super().validate_reserved_batches()
		return _validate_reserved_batches_fair(self)


def _row_batches(item):
	"""The batches a note row takes: its batch field, else its bundle's batches."""
	if item.get("batch_no"):
		return {item.batch_no}
	if item.get("serial_and_batch_bundle"):
		return set(frappe.get_all("Serial and Batch Entry", filters={"parent": item.serial_and_batch_bundle,
			"batch_no": ("is", "set")}, pluck="batch_no"))
	return set()


def _validate_reserved_batches_fair(doc):
	"""For each row against a Sales Order: for each of its batches that other orders hold (submitted Stock
	Reservation Entries, qty - delivered, read with contractapi._holds), the batch stock left after this note must
	cover what they still hold."""
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	from upande_coffee.api.contractapi import PRECISION, _holds

	if not frappe.db.get_single_value("Stock Settings", "enable_stock_reservation"):
		return

	for item in doc.items:
		order = item.get("against_sales_order")
		if not order:
			continue
		batches = sorted(_row_batches(item))
		if not batches:
			continue
		holds = _holds(item.warehouse, batches)
		for batch in batches:
			others = [h for h in holds.get(batch, []) if h["sales_order"] != order]
			held = flt(sum(h["kg"] for h in others), PRECISION)
			if held <= 0:
				continue
			left = flt(get_batch_qty(batch, item.warehouse, posting_date=doc.posting_date,
				posting_time=doc.posting_time, consider_negative_batches=True), PRECISION)
			if left + 10 ** -PRECISION >= held:
				continue
			frappe.throw(
				_("The batch {0} is reserved for {1}: {2} kg still held, but {3} {4} leaves only {5} kg of it "
					"(row {6}, against Sales Order {7}).").format(
					frappe.bold(batch),
					", ".join(f"Sales Order {frappe.bold(h['sales_order'])} ({h['kg']} kg)" for h in others),
					held, doc.doctype, frappe.bold(doc.name), left, item.idx, frappe.bold(order)),
				title=_("Reserved Batch Conflict"),
			)
