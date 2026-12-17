# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Final Quality Analysis Report: the paper cupping form, one per Normal outturn.

Option fields link to Cupping Option rows of their own list; classes come from
the Cupping Marks Band guide. A cup label that disagrees with the cup class is
a WARNING only — the report never blocks the outturn, dispatch or invoice.
"""

import re

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

from upande_coffee.quality import cupping
from upande_coffee.quality.seed import GRADES

# report field -> the Cupping Option list it picks from
SINGLE = {
	"crop_type": "Crop Type", "size": "Size", "colour": "Colour", "roast_type": "Roast Type",
	"centre_cut": "Centre Cut", "acidity": "Acidity", "body": "Body", "cup_quality_label": "Cup Quality Label",
}
MULTI = {"green_defects": "Green Defect", "roast_defects": "Roast Defect", "taints": "Taint", "flavour_aroma": "Flavour Aroma"}
CLASS_FIELDS = ("green_quality", "roast_quality", "cup_quality")


def grade_code(item):
	"""'Coffee Grade AA-OG' -> 'AA'; '' when it is not a paper grade."""
	short = re.sub(r"^Coffee Grade\s+", "", item or "").strip().upper()
	short = re.split(r"[\s\-]", short)[0] if short else ""
	return short if short in GRADES else ""


def coffee_year_for(date):
	"""'2026/27' from the Coffee Season covering date (else the active one)."""
	date = getdate(date)
	seasons = frappe.get_all("Coffee Season", fields=["season_name", "start_date", "end_date", "is_active"],
		order_by="start_date desc")
	covering = [s for s in seasons if s.start_date and s.end_date and s.start_date <= date <= s.end_date]
	pool = covering or [s for s in seasons if s.is_active]
	for s in pool:
		if re.fullmatch(r"\d{4}/\d{2}", (s.season_name or "").strip()):
			return s.season_name.strip()
	if pool and pool[0].start_date:
		y = pool[0].start_date.year
		return "{0}/{1:02d}".format(y, (y + 1) % 100)
	return ""


class CoffeeQualityAnalysis(Document):
	def before_insert(self):
		# a re-cup after a cancel continues the cancelled report's name chain (QA-12EM0006-1)
		if not self.amended_from and self.outturn_no:
			last = frappe.get_all("Coffee Quality Analysis", filters={"outturn_no": self.outturn_no, "docstatus": 2},
				pluck="name", order_by="creation desc", limit=1)
			if last and not frappe.db.exists("Coffee Quality Analysis", {"amended_from": last[0]}):
				self.amended_from = last[0]

	def autoname(self):
		self.name = "QA-" + (self.outturn_no or "").strip()

	def before_validate(self):
		self.fill_from_statement()
		self.fill_grades()

	def validate(self):
		for f, label in (("outturn_statement", _("Outturn statement")), ("outturn_no", _("Outturn no.")),
				("date_cupped", _("Date cupped")), ("grower_name_code", _("Grower name / code"))):
			if not (self.get(f) or "").__str__().strip():
				frappe.throw(_("{0} is required.").format(label))
		self.check_statement()
		self.check_options()
		self.check_classes()
		self.check_one_live_report()
		self.check_cup_label()

	def before_submit(self):
		if self.cupped_by and self.cupped_by == frappe.session.user:
			frappe.throw(_("The report must be checked by someone other than the cupper ({0}).").format(self.cupped_by))
		self.checked_by = frappe.session.user

	# ── filling ────────────────────────────────────────────────────────────────
	def fill_from_statement(self):
		if not self.outturn_statement:
			return
		st = frappe.db.get_value("Outturn Statement", self.outturn_statement, ["outturn_number", "grower"], as_dict=True)
		if st:
			self.outturn_no = st.outturn_number or self.outturn_no
			if not (self.grower_name_code or "").strip():
				self.grower_name_code = st.grower
		if not self.coffee_year and self.date_cupped:
			self.coffee_year = coffee_year_for(self.date_cupped)
		if not self.cupped_by:
			self.cupped_by = frappe.session.user

	def fill_grades(self):
		have = {(r.grade or "").upper(): r for r in self.grades}
		milled = set()
		if self.outturn_statement:
			for item in frappe.get_all("Outturn Details", filters={"parent": self.outturn_statement,
					"parenttype": "Outturn Statement"}, pluck="grade"):
				if grade_code(item):
					milled.add(grade_code(item))
		rows = []
		for g in GRADES:
			r = have.get(g) or frappe._dict(grade=g)
			rows.append({"grade": g, "cbk_class": (r.get("cbk_class") or "").strip(), "on_statement": 1 if g in milled else 0,
				"meaning": cupping.meaning((r.get("cbk_class") or "").strip())})
		self.set("grades", rows)

	# ── checks ─────────────────────────────────────────────────────────────────
	def check_statement(self):
		st = frappe.db.get_value("Outturn Statement", self.outturn_statement, ["docstatus", "outturn_type"], as_dict=True)
		if not st:
			frappe.throw(_("Outturn statement {0} not found.").format(self.outturn_statement))
		if st.outturn_type != "Normal":
			frappe.throw(_("Only Normal outturns get a quality report; {0} is a {1}.").format(self.outturn_statement, st.outturn_type))
		if st.docstatus != 1 and self.docstatus == 0 and not self.flags.relinking:
			frappe.throw(_("Submit outturn statement {0} before cupping it.").format(self.outturn_statement))

	def check_options(self):
		names = [self.get(f) for f in SINGLE if self.get(f)] + [r.option for f in MULTI for r in self.get(f)]
		lists = dict(frappe.get_all("Cupping Option", filters={"name": ["in", names or [""]]},
			fields=["name", "option_list"], as_list=True))
		for f, lst in SINGLE.items():
			v = self.get(f)
			if v and lists.get(v) != lst:
				frappe.throw(_("{0}: {1} is not in the {2} list.").format(self.meta.get_label(f), v, lst))
		for f, lst in MULTI.items():
			seen = set()
			for r in self.get(f):
				if lists.get(r.option) != lst:
					frappe.throw(_("{0}: {1} is not in the {2} list.").format(self.meta.get_label(f), r.option, lst))
				if r.option in seen:
					frappe.throw(_("{0}: {1} is ticked twice.").format(self.meta.get_label(f), r.option))
				seen.add(r.option)

	def check_classes(self):
		ok = cupping.classes()
		for f in CLASS_FIELDS:
			v = (self.get(f) or "").strip()
			self.set(f, v)
			if v and not cupping.is_class(v):
				frappe.throw(_("{0}: '{1}' is not a CBK class in the Cupping Marks guide ({2}).").format(
					self.meta.get_label(f), v, ", ".join(ok)))
		for r in self.grades:
			if r.cbk_class and not cupping.is_class(r.cbk_class):
				frappe.throw(_("Grade {0}: '{1}' is not a CBK class in the Cupping Marks guide.").format(r.grade, r.cbk_class))

	def check_one_live_report(self):
		f = {"outturn_statement": self.outturn_statement, "docstatus": ["<", 2]}
		if not self.is_new():
			f["name"] = ["!=", self.name]
		other = frappe.db.get_value("Coffee Quality Analysis", f, "name")
		if other:
			frappe.throw(_("Outturn {0} already has quality report {1}. Open that one, or cancel it to re-cup.").format(
				self.outturn_no, other))

	def check_cup_label(self):
		label = frappe.db.get_value("Cupping Option", self.cup_quality_label, "value") if self.cup_quality_label else ""
		self.cup_label_warning = ""
		if not cupping.label_agrees(self.cup_quality, label):
			self.cup_label_warning = _("Cup quality class {0} ({1}) does not usually go with the label '{2}'. Check the cup quality, or the label.").format(
				self.cup_quality, cupping.meaning(self.cup_quality), label)
			frappe.msgprint(self.cup_label_warning, indicator="orange", title=_("Check the cup quality"))


# ── Outturn Statement hooks ────────────────────────────────────────────────────
def statement_before_cancel(doc, method=None):
	"""A quality report describes the coffee: it never blocks cancelling the statement."""
	ignore = list(doc.get("ignore_linked_doctypes") or [])
	if "Coffee Quality Analysis" not in ignore:
		ignore.append("Coffee Quality Analysis")
	doc.ignore_linked_doctypes = ignore


def statement_relink_reports(doc, method=None):
	"""When an amended statement is submitted, its live report follows it."""
	if not doc.get("amended_from"):
		return
	for name in frappe.get_all("Coffee Quality Analysis", filters={"outturn_statement": doc.amended_from,
			"docstatus": ["<", 2]}, pluck="name"):
		frappe.db.set_value("Coffee Quality Analysis", name, "outturn_statement", doc.name, update_modified=False)
		frappe.get_doc("Coffee Quality Analysis", name).add_comment("Info",
			_("Outturn statement {0} was amended to {1}; this report now points at {1}.").format(doc.amended_from, doc.name))
