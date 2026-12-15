# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Delivery Note extension (hooks.extend_doctype_class): ERPNext's reserved-batch check, made fair for coffee trucks.

ERPNext's StockController.validate_reserved_batches (after the stock ledger posts) compares each note row with every
reservation of the same item in the note's batches, and refuses the row when that reservation belongs to another
order and the row's qty >= that batch's stock, without asking whether the reserved batch is the row's own batch or
whether the other order still gets its kg. A contract truck of one grade from two rounds (two orders) then
"conflicts" with itself, and a truck taking its own share of a lot held by two contracts is refused.
For notes with coffee lot rows (custom_outturn_number) a row is refused only when the stock left in one of its own
batches after this note is less than what other orders still hold on that batch (contractapi.refuse_if_holds_eaten,
shared with the held-lot guard on every other stock document); cancels and returns are not checked. Every other
note runs ERPNext's method unchanged."""

import frappe


class CoffeeDeliveryNote:
	def validate_reserved_batches(self):
		if not any(item.get("custom_outturn_number") for item in self.items):
			return super().validate_reserved_batches()
		return _validate_reserved_batches_fair(self)


def _validate_reserved_batches_fair(doc):
	"""For each row against a Sales Order: for each of its batches that other orders hold (submitted Stock
	Reservation Entries, qty - delivered, read with contractapi._holds), the batch stock left after this note must
	cover what they still hold (contractapi.refuse_if_holds_eaten, the same check every other stock document gets).
	A cancel or a return puts coffee back: nothing to check (ERPNext's own check skips them too)."""
	from upande_coffee.api.contractapi import refuse_if_holds_eaten

	if doc.docstatus == 2 or doc.get("is_return"):
		return
	if not frappe.db.get_single_value("Stock Settings", "enable_stock_reservation"):
		return
	refuse_if_holds_eaten(doc, [(item, item.warehouse, item.against_sales_order) for item in doc.items
		if item.get("against_sales_order") and item.get("warehouse")])
