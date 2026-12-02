# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from upande_coffee.coffee_production.nursery import compute_lot, refresh_consignment


class NurseryLot(Document):
	def validate(self):
		if self.consignment:
			cv = frappe.db.get_value("Seed Consignment", self.consignment, "variety")
			if cv and cv != self.variety:
				frappe.throw(_("Consignment {0} is {1}, not {2}.").format(self.consignment, cv, self.variety))
		compute_lot(self)

	def on_update(self):
		refresh_consignment(self.consignment)
		before = self.get_doc_before_save()
		if before and before.consignment and before.consignment != self.consignment:
			refresh_consignment(before.consignment)

	def on_trash(self):
		if frappe.db.exists("Seedling Dispatch Item", {"lot": self.name}):
			frappe.throw(_("Seedlings from this lot have been dispatched; close it instead of deleting."))

	def after_delete(self):
		refresh_consignment(self.consignment)
