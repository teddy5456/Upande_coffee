# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class CoffeeNurserySettings(Document):
	def validate(self):
		total = flt(self.csr_pct) + flt(self.infilling_pct) + flt(self.external_pct)
		if abs(total - 100) > 0.01:
			frappe.throw(_("CSR, infilling and external sale shares add up to {0}%, not 100%.").format(total))
		if (self.capacity or 0) <= 0:
			frappe.throw(_("Capacity must be more than zero."))
