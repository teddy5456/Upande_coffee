# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class AnaerobicContainer(Document):
	def validate(self):
		if not self.warehouse:
			from upande_coffee.post_harvest import anaerobic

			self.warehouse = anaerobic.make_warehouse(self.container_name)
