# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Delivery Note extension (hooks.extend_doctype_class): ERPNext's reserved-batch check, per batch for coffee trucks.

ERPNext's StockController.validate_reserved_batches (after the stock ledger posts) compares each note row with every
reservation of the same item in the note's batches, and refuses the row when that reservation belongs to another
order and the row's qty >= that batch's stock, without asking whether the reserved batch is the row's own batch.
A contract truck carrying lots of one grade from two rounds (two orders) then "conflicts" with itself whenever a
lot leaves whole. For notes with coffee lot rows (custom_outturn_number) the same check runs, with the same message,
comparing each row only with reservations of its own batch. Every other note runs ERPNext's method unchanged."""

import frappe
from frappe import _


class CoffeeDeliveryNote:
	def validate_reserved_batches(self):
		if not any(item.get("custom_outturn_number") for item in self.items):
			return super().validate_reserved_batches()
		return _validate_reserved_batches_per_batch(self)


def _row_batches(item):
	"""The batches a note row takes: its batch field, else its bundle's batches."""
	if item.get("batch_no"):
		return {item.batch_no}
	if item.get("serial_and_batch_bundle"):
		return set(frappe.get_all("Serial and Batch Entry", filters={"parent": item.serial_and_batch_bundle,
			"batch_no": ("is", "set")}, pluck="batch_no"))
	return set()


def _validate_reserved_batches_per_batch(doc):
	"""erpnext StockController.validate_reserved_batches for a Delivery Note, with one added condition: a
	reservation is compared with a row only when it reserves one of the row's own batches."""
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	if not frappe.db.get_single_value("Stock Settings", "enable_stock_reservation"):
		return

	batches = frappe.get_all(
		"Serial and Batch Entry",
		filters={"voucher_type": doc.doctype, "voucher_no": doc.name, "docstatus": 1,
			"batch_no": ("is", "set"), "qty": ("<", 0)},
		pluck="batch_no",
	)
	if not batches:
		return

	field = ["Sales Order", "against_sales_order"]
	reserved_batches_data = doc.get_reserved_batches(batches)
	for item in doc.items:
		if not item.get(field[1]):
			continue
		value = item.get(field[1])
		own = None
		for row in reserved_batches_data:
			if row.item_code != item.get("item_code"):
				continue
			if row.voucher_no == value:
				continue
			if own is None:
				own = _row_batches(item)
			if row.batch_no not in own:
				continue  # another order's reservation of another batch: not this row's stock

			batch_qty = get_batch_qty(row.batch_no, row.warehouse, posting_date=doc.posting_date,
				posting_time=doc.posting_time, consider_negative_batches=True)
			if item.get("qty") < batch_qty:
				continue

			frappe.throw(
				_(
					"The batch {0} is already reserved in {1} {2}. So, cannot proceed with the {3} {4}, which is created against the {5} {6}."
				).format(
					frappe.bold(row.batch_no),
					frappe.bold(row.voucher_type),
					frappe.bold(row.voucher_no),
					frappe.bold(doc.doctype),
					frappe.bold(doc.name),
					frappe.bold(field[0]),
					frappe.bold(value),
				),
				title=_("Reserved Batch Conflict"),
			)
