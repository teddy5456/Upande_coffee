# Copyright (c) 2026, Upande and contributors
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from upande_coffee.upande_coffee.report.outgrower_coffee_report import outgrower_coffee_report as rep


class TestOutgrowerReport(IntegrationTestCase):
	def test_short_grade(self):
		self.assertEqual(rep.short_grade("Coffee Grade AA"), "AA")
		self.assertEqual(rep.short_grade("Coffee Grade UG1"), "UG1")
		self.assertEqual(rep.short_grade("Coffee Grade AB-OG"), "AB")

	def setUp(self):
		frappe.db.savepoint("ogr_test")

	def tearDown(self):
		frappe.db.rollback(save_point="ogr_test")

	def test_charges_sorted_by_kind(self):
		s = frappe.get_cached_doc("Coffee Settings")
		items = [("T-MILL", 91.8), ("T-HAND", 56.75), ("T-TRANS", 84.5)]
		with patch.object(s, "endebess_milling_item", "T-MILL"), patch.object(s, "endebess_handling_item", "T-HAND"), \
			patch.object(s, "endebess_transport_item", "T-TRANS"):
			r = self._charges(items)
		self.assertEqual((r["milling"], r["handling"], r["transport"]), (91.8, 56.75, 84.5))
		self.assertEqual((r["charges_total"], r["currency"], r["note_status"]), (233.05, "USD", "Submitted"))
		self.assertEqual(r["invoice_status"], "Not Created")

	def _charges(self, items):
		dn = frappe.get_doc({"doctype": "Delivery Note", "name": "TEST-OGR-DN", "docstatus": 1, "currency": "USD",
			"grand_total": 233.05, "total_taxes_and_charges": 0})
		dn.db_insert()
		for n, (code, amt) in enumerate(items):
			frappe.get_doc({"doctype": "Delivery Note Item", "parent": dn.name, "parenttype": "Delivery Note",
				"parentfield": "items", "idx": n + 1, "item_code": code, "amount": amt}).db_insert()
		return rep.charges(dn.name)

	def test_totals_add_up(self):
		cols, rows = rep.execute({"from_date": "2000-01-01"})
		plain = [r for r in rows if not r.get("is_total")]
		if not plain:
			self.skipTest("no outgrower outturns on this site")
		total = next(r for r in rows if r.get("grower") == "All outgrowers")
		for cur in {r["currency"] for r in plain if r.get("currency")}:
			mine = [r for r in plain if r.get("currency") == cur]
			line = next((r for r in rows if r.get("grower") == f"Charges in {cur}"), total)
			self.assertAlmostEqual(line["charges_total"] or 0, sum(r["charges_total"] or 0 for r in mine), places=2)
		self.assertAlmostEqual(total["output_weight"], sum(r["output_weight"] or 0 for r in plain))
		grade_keys = [c["fieldname"] for c in cols if c["fieldname"].startswith("g_")]
		self.assertAlmostEqual(sum(total[k] or 0 for k in grade_keys), sum(sum(r[k] or 0 for k in grade_keys) for r in plain))

	def test_harvest_manager_can_export(self):
		from upande_coffee.sales.setup import after_migrate

		after_migrate()
		row = frappe.db.get_value("Custom DocPerm", {"parent": "Outturn Statement", "role": "Coffee Harvest Manager",
			"permlevel": 0, "if_owner": 0}, ["read", "report", "export"], as_dict=True)
		self.assertEqual((row.read, row.report, row.export), (1, 1, 1))

	def test_received_less_empty_bags_is_input(self):
		o = frappe._dict(name="T-OT", grower="G", milled=None, mill_class="", bag_count=24, parchment_weight=2270,
			initial_weight=2243, output_weight=1690, grades={}, linked_delivery_note=None, note_status=None,
			sales_invoice=None, invoice_status=None, currency=None, basis="", charges_total=None)
		row = rep._row(o, [])
		self.assertEqual((row["parchment_weight"], row["empty_bags_kg"], row["net_parchment"]), (2270, 27, 2243))
		labels = [c["label"] for c in rep.get_columns([])]
		self.assertEqual(labels[5:8], ["Received (kg)", "Empty Bags (kg)", "Input to Mill (kg)"])
		total = rep._sum([row, row], [], "t")
		self.assertEqual(total["empty_bags_kg"], 54)
