# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from upande_coffee.coffee_production.nursery import compute_reservation


class SeedlingReservation(Document):
	def validate(self):
		if (self.qty or 0) <= 0:
			frappe.throw(_("Reserve at least one seedling."))
		if not self.recipient and self.customer:
			self.recipient = frappe.db.get_value("Customer", self.customer, "customer_name")
		if not self.recipient and self.destination_block:
			self.recipient = self.destination_block
		compute_reservation(self)

	def on_trash(self):
		if frappe.db.exists("Seedling Dispatch", {"reservation": self.name, "docstatus": 1}):
			frappe.throw(_("Seedlings have been dispatched against this reservation; cancel it instead."))
