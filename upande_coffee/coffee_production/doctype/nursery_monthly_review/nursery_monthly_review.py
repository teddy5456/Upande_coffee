# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt, get_first_day


class NurseryMonthlyReview(Document):
	def validate(self):
		self.month = get_first_day(self.month)
		dup = frappe.db.get_value(
			"Nursery Monthly Review",
			{"month": self.month, "docstatus": ["<", 2], "name": ["!=", self.name]},
		)
		if dup:
			frappe.throw(_("{0} already covers this month.").format(dup))
		for r in self.labour:
			r.cost = flt(r.man_days) * flt(r.rate)
		self.total_man_days = flt(sum(flt(r.man_days) for r in self.labour), 2)
		self.total_labour_cost = sum(flt(r.cost) for r in self.labour)
		self.total_fertiliser_cost = sum(flt(r.cost) for r in self.fertiliser)
