# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, flt


class NurseryDailyCheck(Document):
	def validate(self):
		lots = {}
		for r in self.beds:
			if r.lot:
				lot = lots.get(r.lot) or frappe.db.get_value(
					"Nursery Lot", r.lot, ["bed", "potting_bed", "variety"], as_dict=True
				)
				lots[r.lot] = lot
				if r.bed not in (lot.bed, lot.potting_bed):
					bt = frappe.db.get_value("Nursery Bed", r.bed, "bed_type")
					if bt not in ("Sick Bed", "Quarantine"):
						frappe.throw(_("Row {0}: lot {1} is not on bed {2}.").format(r.idx, r.lot, r.bed))
				r.variety = lot.variety
			moved = cint(r.losses) + cint(r.to_sick_bed) + cint(r.to_quarantine)
			if moved and not r.lot:
				frappe.throw(_("Row {0}: pick the lot the lost or moved plants came from.").format(r.idx))
			if not (r.pests_found or r.diseases_found):
				r.severity = r.severity or "None"
		self.beds_with_pd = sum(1 for r in self.beds if r.pests_found or r.diseases_found)
		self.water_required_l = flt(sum(flt(r.water_required_l) for r in self.beds), 1)
		self.water_applied_l = flt(sum(flt(r.water_applied_l) for r in self.beds), 1)
		self.beds_weedy = sum(1 for r in self.beds if r.weed_level in ("Moderate", "Heavy") and not r.weeded)
		self.total_losses = sum(cint(r.losses) for r in self.beds)
		self.total_moved = sum(cint(r.to_sick_bed) + cint(r.to_quarantine) for r in self.beds)

	def on_submit(self):
		for r in self.beds:
			if not r.lot:
				continue
			cause = r.pest_disease or r.remarks or ""
			lot = None
			for movement, qty in (("To Sick Bed", r.to_sick_bed), ("To Quarantine", r.to_quarantine), ("Loss", r.losses)):
				if cint(qty) <= 0:
					continue
				lot = lot or frappe.get_doc("Nursery Lot", r.lot)
				lot.append("movements", {
					"date": self.check_date, "movement": movement, "qty": cint(qty),
					"from_area": "Bed", "cause": cause, "source": self.name,
				})
			if lot:
				lot.flags.ignore_permissions = True
				lot.save()

	def on_cancel(self):
		lots = {r.lot for r in self.beds if r.lot}
		for name in lots:
			lot = frappe.get_doc("Nursery Lot", name)
			keep = [m for m in lot.movements if m.source != self.name]
			if len(keep) != len(lot.movements):
				lot.movements = keep
				lot.flags.ignore_permissions = True
				lot.save()
