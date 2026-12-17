# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from upande_coffee.quality.cupping import MAX_MARK, clear_cache


class CuppingMarksBand(Document):
	def validate(self):
		self.cbk_class = (self.cbk_class or "").strip()
		if not 0 <= flt(self.mark_from) <= flt(self.mark_to) <= MAX_MARK:
			frappe.throw(_("Marks must run from low to high, between 0 and {0}.").format(MAX_MARK))
		for row in self.matching_cup_labels:
			if frappe.db.get_value("Cupping Option", row.option, "option_list") != "Cup Quality Label":
				frappe.throw(_("{0} is not a Cup Quality Label.").format(row.option))

	def on_update(self):
		clear_cache()
