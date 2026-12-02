# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

from frappe.model.document import Document
from frappe.utils import flt


class NurseryPurchase(Document):
	def validate(self):
		for r in self.items:
			r.amount = flt(r.qty) * flt(r.rate)
		self.total = sum(flt(r.amount) for r in self.items)
