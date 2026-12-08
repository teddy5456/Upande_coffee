# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class MoistureReading(Document):
	def validate(self):
		if not 0 <= flt(self.moisture_pct) <= 60:
			frappe.throw(_("Moisture must be between 0 and 60 %."))
		if not self.drying_assignment:
			from upande_coffee.post_harvest import moisture

			self.drying_assignment = moisture.open_assignment(self.drying_table)

	def on_update(self):
		from upande_coffee.post_harvest import moisture

		moisture.set_latest(self.drying_table)

	def on_trash(self):
		self.flags.table = self.drying_table

	def after_delete(self):
		from upande_coffee.post_harvest import moisture

		moisture.set_latest(self.flags.table or self.drying_table)
