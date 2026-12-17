# Copyright (c) 2026, Upande and contributors
"""Final Quality Analysis Report: guide lookups, validation and the sample sheet."""

import frappe
from frappe.tests import IntegrationTestCase

from upande_coffee.api import cuppingapi
from upande_coffee.quality import cupping
from upande_coffee.quality.seed import band_dicts, option_name, seed_cupping_lists
from upande_coffee.upande_coffee.doctype.coffee_quality_analysis.coffee_quality_analysis import (
	grade_code, statement_before_cancel)

BANDS = band_dicts()
OT = "ZQ12EM0006"
CUPPER, CHECKER = "cqa-cupper@example.com", "cqa-checker@example.com"


def score(mark):
	b = cupping.pick_mark(BANDS, mark)
	return b and b["score"]


class TestBands(IntegrationTestCase):
	def test_edges(self):
		for mark, want in [(0, "E="), (1.0, "E="), (1.1, "E-"), (7.5, "C+"), (7.55, "C+"), (7.6, "B/C"), (8.5, "B"),
				(5.95, "D+"), (1.05, "E="), (8.05, "B/C")]:
			self.assertEqual(score(mark), want, mark)

	def test_every_lower_bound_and_upper_bound(self):
		for b in BANDS:
			self.assertEqual(score(b["mark_from"]), b["score"])
			self.assertEqual(score(b["mark_to"]), b["score"])

	def test_out_of_range(self):
		for mark in (-0.1, 8.51, 8.6, None, "x", "", float("nan"), True):
			self.assertIsNone(cupping.pick_mark(BANDS, mark), mark)
		self.assertEqual(score("6.5"), "C")

	def test_class_lookup(self):
		for b in BANDS:
			got = cupping.pick_class(BANDS, b["cbk_class"])
			self.assertEqual(got["cbk_class"], b["cbk_class"])
			self.assertIn(got["quality"], b["quality"])
		self.assertEqual(cupping.pick_class(BANDS, "4-")["quality"], "ABOUT FAQ")
		self.assertEqual(cupping.pick_class(BANDS, "6++")["score"], "D=")  # duplicate class: first in guide order
		for bad in ("9", "", None, "4--"):
			self.assertIsNone(cupping.pick_class(BANDS, bad))

	def test_grade_code(self):
		self.assertEqual(grade_code("Coffee Grade AA"), "AA")
		self.assertEqual(grade_code("Coffee Grade AA-OG"), "AA")
		self.assertEqual(grade_code("Coffee Grade UG1"), "UG1")
		self.assertEqual(grade_code("Coffee Grade NH"), "")


def _user(email):
	if not frappe.db.exists("User", email):
		frappe.get_doc({"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0,
			"roles": [{"role": "Coffee Harvest Manager"}]}).insert(ignore_permissions=True)
	return email


def _statement(name=OT, docstatus=1, otype="Normal", grades=("Coffee Grade AA", "Coffee Grade AB-OG", "Coffee Grade TT")):
	if frappe.db.exists("Outturn Statement", name):
		return name
	doc = frappe.get_doc({"doctype": "Outturn Statement", "name": name, "outturn_number": name, "grower": "ELGON",
		"outturn_type": otype, "docstatus": docstatus,
		"table_cyvh": [{"grade": g, "net_weight": 100} for g in grades]})
	doc.db_insert()
	for i, row in enumerate(doc.table_cyvh):
		row.parent, row.parenttype, row.parentfield, row.idx = name, "Outturn Statement", "table_cyvh", i + 1
		row.db_insert()
	return name


def sample(**over):
	o = lambda lst, v: option_name(lst, v)
	d = {"outturn_statement": _statement(), "date_cupped": "2026-12-16", "grower_name_code": "ELGON",
		"coffee_year": "2026/27", "crop_type": o("Crop Type", "Late Crop"),
		"size": o("Size", "Medium"), "colour": o("Colour", "Brownish Grey Green"),
		"green_defects": [o("Green Defect", v) for v in ("Ambers", "Blacks", "Diseased", "Immatures", "Ragged", "Slightly Coated")],
		"roast_type": o("Roast Type", "Ordinary"), "centre_cut": o("Centre Cut", "Normal"), "roast_defects": [o("Roast Defect", "Pales")],
		"acidity": o("Acidity", "Medium"), "body": o("Body", "Light Medium"),
		"flavour_aroma": [o("Flavour Aroma", "Chocolate"), o("Flavour Aroma", "Floral")],
		"cup_quality_label": o("Cup Quality Label", "FAQ"),
		"green_quality": "4", "roast_quality": "4", "cup_quality": "4",
		"grades": [{"grade": g, "cbk_class": c} for g, c in {"AA": "4", "AB": "4", "PB": "4", "C": "4-", "TT": "1", "UG": "5"}.items()],
		"comments": "Medium acidity, light medium body. 4 FAQ"}
	d.update(over)
	return d


class TestReport(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		seed_cupping_lists()
		cupping.clear_cache()
		_user(CUPPER), _user(CHECKER)
		frappe.db.delete("Coffee Quality Analysis", {"outturn_no": ["like", "ZQ%"]})

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def save_as(self, user, data):
		frappe.set_user(user)
		try:
			return cuppingapi.save_report(data)
		finally:
			frappe.set_user("Administrator")

	def test_sample_sheet_saves_and_is_checked_by_someone_else(self):
		r = self.save_as(CUPPER, sample())
		self.assertEqual(r["name"], "QA-" + OT)
		self.assertEqual(r["outturn_no"], OT)
		g = {x["grade"]: x for x in r["grades"]}
		self.assertEqual(len(g), 15)
		self.assertEqual(g["C"]["cbk_class"], "4-")
		self.assertEqual(g["C"]["meaning"], "ABOUT FAQ · LMBA (Light Medium Body Acidity)")
		self.assertEqual(g["E"]["cbk_class"], "")
		self.assertEqual((g["TT"]["cbk_class"], g["TT"]["meaning"]), ("1", ""))  # CBK class outside the guide
		self.assertEqual((g["AA"]["on_statement"], g["AB"]["on_statement"], g["TT"]["on_statement"], g["PB"]["on_statement"]), (1, 1, 1, 0))
		self.assertEqual(r["cup_label_warning"], "")
		frappe.set_user(CUPPER)
		self.assertRaisesRegex(frappe.ValidationError, "someone other than the cupper", cuppingapi.submit_report, r["name"])
		frappe.set_user(CHECKER)
		done = cuppingapi.submit_report(r["name"])
		self.assertEqual((done["docstatus"], done["checked_by"]), (1, CHECKER))
		frappe.set_user("Administrator")
		html = frappe.get_print("Coffee Quality Analysis", r["name"], "Final Quality Analysis Report")
		for text in ("Final Quality Analysis Report", OT, "ELGON", "2026/27", "Brownish Grey Green", "FAQ · MBLMA", "—",
				"Medium acidity, light medium body. 4 FAQ"):
			self.assertIn(text, html)

	def test_required_fields(self):
		r = self.save_as(CUPPER, sample())
		self.assertRaisesRegex(frappe.ValidationError, "Date cupped", self.save_as, CUPPER, {"name": r["name"], "date_cupped": ""})
		frappe.db.set_value("Outturn Statement", OT, "grower", "")
		self.assertRaisesRegex(frappe.ValidationError, "Grower", self.save_as, CUPPER, {"name": r["name"], "grower_name_code": ""})
		self.assertRaises(frappe.ValidationError, self.save_as, CUPPER, sample(outturn_statement=""))

	def test_grower_and_year_fill_in(self):
		r = self.save_as(CUPPER, sample(grower_name_code="", coffee_year=""))
		self.assertEqual(r["grower_name_code"], "ELGON")
		self.assertRegex(r["coffee_year"] or "", r"^\d{4}/\d{2}$|^$")

	def test_bad_class_refused_blank_allowed(self):
		for bad in ("A", "11", "4--", "0"):
			self.assertRaisesRegex(frappe.ValidationError, "not a CBK class", self.save_as, CUPPER, sample(cup_quality=bad))
		bad = sample(grades=[{"grade": "AA", "cbk_class": "A"}])
		self.assertRaisesRegex(frappe.ValidationError, "Grade AA", self.save_as, CUPPER, bad)
		r = self.save_as(CUPPER, sample(green_quality="", roast_quality=""))
		self.assertEqual(r["green_quality"], None if r["green_quality"] is None else "")

	def test_option_from_wrong_list_refused(self):
		self.assertRaisesRegex(frappe.ValidationError, "not in the Size list", self.save_as, CUPPER,
			sample(size=option_name("Body", "Medium")))

	def test_one_live_report_per_outturn(self):
		self.save_as(CUPPER, sample())
		self.assertRaisesRegex(frappe.ValidationError, "already has quality report", self.save_as, CUPPER, sample())

	def test_mismatch_warns_but_saves(self):
		r = self.save_as(CUPPER, sample(cup_quality_label=option_name("Cup Quality Label", "Grinder")))
		self.assertTrue(r["name"])
		self.assertIn("does not usually go with", r["cup_label_warning"])

	def test_draft_or_super_statement_refused(self):
		_statement("ZQDRAFT01", docstatus=0)
		self.assertRaisesRegex(frappe.ValidationError, "Submit outturn statement", self.save_as, CUPPER,
			sample(outturn_statement="ZQDRAFT01"))
		_statement("ZQSUPER01", otype="Super Outturn")
		self.assertRaisesRegex(frappe.ValidationError, "Only Normal outturns", self.save_as, CUPPER,
			sample(outturn_statement="ZQSUPER01"))

	def test_recup_keeps_history(self):
		r = self.save_as(CUPPER, sample())
		frappe.set_user(CHECKER)
		cuppingapi.submit_report(r["name"])
		new = cuppingapi.recup(r["name"])
		self.assertEqual(new["name"], "QA-" + OT + "-1")
		self.assertEqual(new["amended_from"], r["name"])
		self.assertEqual(new["docstatus"], 0)
		self.assertEqual(frappe.db.get_value("Coffee Quality Analysis", r["name"], "docstatus"), 2)

	def test_new_report_after_cancel_continues_name_chain(self):
		r = self.save_as(CUPPER, sample())
		frappe.set_user(CHECKER)
		cuppingapi.submit_report(r["name"])
		frappe.get_doc("Coffee Quality Analysis", r["name"]).cancel()
		again = self.save_as(CUPPER, sample())
		self.assertEqual(again["name"], "QA-" + OT + "-1")

	def test_statement_cancel_ignores_report_and_amend_relinks(self):
		r = self.save_as(CUPPER, sample())
		st = frappe.get_doc("Outturn Statement", OT)
		statement_before_cancel(st)
		self.assertIn("Coffee Quality Analysis", st.ignore_linked_doctypes)
		from upande_coffee.upande_coffee.doctype.coffee_quality_analysis.coffee_quality_analysis import statement_relink_reports
		statement_relink_reports(frappe._dict(name=OT + "-1", amended_from=OT))
		self.assertEqual(frappe.db.get_value("Coffee Quality Analysis", r["name"], "outturn_statement"), OT + "-1")

	def test_get_report_prefills_and_list_filters(self):
		_statement()
		new = cuppingapi.get_report(outturn_statement=OT)
		self.assertFalse(new["name"] and frappe.db.exists("Coffee Quality Analysis", new["name"]))
		self.assertEqual((new["outturn_no"], new["grower_name_code"], len(new["grades"])), (OT, "ELGON", 15))
		r = self.save_as(CUPPER, sample())
		self.assertEqual(cuppingapi.get_report(outturn_statement=OT)["name"], r["name"])
		self.assertEqual([x.name for x in cuppingapi.list_reports(outturn="ZQ12EM")["rows"]], [r["name"]])
		self.assertEqual(cuppingapi.list_reports(outturn="ZQ12EM", cup_quality="5")["rows"], [])
		self.assertEqual(len(cuppingapi.list_reports(grower="elgon", from_date="2026-12-16", to_date="2026-12-16",
			outturn="ZQ")["rows"]), 1)

	def test_guide_api(self):
		g = cuppingapi.get_guide()
		self.assertEqual(len(g["bands"]), 14)
		self.assertEqual(g["classes"][:3], ["3", "3-", "4+"])
		self.assertEqual(len(g["options"]["Green Defect"]), 17)
		self.assertEqual(cuppingapi.lookup_mark("7.55")["score"], "C+")
