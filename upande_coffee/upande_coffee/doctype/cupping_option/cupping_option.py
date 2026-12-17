# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

from frappe.model.document import Document

from upande_coffee.quality.cupping import clear_cache


class CuppingOption(Document):
	def validate(self):
		self.value = (self.value or "").strip()

	def on_update(self):
		clear_cache()
