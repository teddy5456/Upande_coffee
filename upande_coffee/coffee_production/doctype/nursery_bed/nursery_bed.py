# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

from frappe.model.document import Document
from frappe.utils import flt


class NurseryBed(Document):
	def validate(self):
		self.bed_code = (self.bed_code or "").strip().upper()
		self.area_m2 = flt(flt(self.length_m) * flt(self.width_m), 2)
