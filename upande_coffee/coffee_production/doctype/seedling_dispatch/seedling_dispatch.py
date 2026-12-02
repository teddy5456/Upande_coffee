# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

from upande_coffee.coffee_production.nursery import refresh_lot, refresh_reservation


class SeedlingDispatch(Document):
	def validate(self):
		need = {}
		for r in self.items:
			if cint(r.qty) <= 0:
				frappe.throw(_("Row {0}: quantity must be more than zero.").format(r.idx))
			lot = frappe.db.get_value("Nursery Lot", r.lot, ["variety", "bed", "healthy", "closed"], as_dict=True)
			if lot.closed:
				frappe.throw(_("Row {0}: lot {1} is closed.").format(r.idx, r.lot))
			r.variety, r.bed, r.available = lot.variety, lot.bed, cint(lot.healthy)
			need[r.lot] = need.get(r.lot, 0) + cint(r.qty)
			if self.docstatus == 0 and need[r.lot] > cint(lot.healthy):
				frappe.throw(
					_("Lot {0} has {1} healthy seedlings; {2} asked for.").format(r.lot, lot.healthy, need[r.lot])
				)
		self.total_qty = sum(cint(r.qty) for r in self.items)
		if self.reservation:
			res = frappe.db.get_value(
				"Seedling Reservation", self.reservation,
				["purpose", "status", "variety", "balance_qty", "recipient", "destination_block"], as_dict=True,
			)
			if res.status == "Cancelled":
				frappe.throw(_("Reservation {0} is cancelled.").format(self.reservation))
			if res.purpose != self.purpose:
				frappe.throw(_("Reservation {0} is for {1}, not {2}.").format(self.reservation, res.purpose, self.purpose))
			if res.variety:
				for r in self.items:
					if r.variety != res.variety:
						frappe.throw(_("Row {0}: reservation wants {1}, lot {2} is {3}.").format(
							r.idx, res.variety, r.lot, r.variety))
			if self.docstatus == 0 and self.total_qty > cint(res.balance_qty):
				frappe.msgprint(
					_("This sends {0} seedlings; the reservation only has {1} left to dispatch.").format(
						self.total_qty, res.balance_qty), indicator="orange", alert=True)
			self.recipient = self.recipient or res.recipient
			self.destination_block = self.destination_block or res.destination_block

	def on_submit(self):
		self._refresh()

	def on_cancel(self):
		self._refresh()

	def _refresh(self):
		for lot in {r.lot for r in self.items}:
			refresh_lot(lot)
		refresh_reservation(self.reservation)
