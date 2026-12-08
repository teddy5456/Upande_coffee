# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class CoffeeSettings(Document):
	def validate(self):
		from upande_coffee.post_harvest import bins

		bins.check_settings(self)
