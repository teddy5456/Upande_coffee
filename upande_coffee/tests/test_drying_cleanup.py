# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today

from upande_coffee.post_harvest import cleanup_drafts
from upande_coffee.post_harvest.takeoff import still_on
from upande_coffee.tests.test_drying_takeoff import BIN, ensure_tables, make_da2, qty


def stuck(rows, removals, end_date=None):
	"""A draft whose team typed Per Coffee Type removals and set it Completed."""
	da = make_da2(rows, start_date=add_days(today(), -3))
	da.removal_mode = "Per Coffee Type"
	da.end_date = end_date or add_days(today(), -1)
	da.set("type_removals", [{"coffee_type": c, "final_weight_kg": kg, "target_bin": b} for c, kg, b in removals])
	da.save()
	frappe.db.set_value("Drying Assignment", da.name, "drying_status", "Completed", update_modified=False)
	return da


class IntegrationTestDryingCleanup(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		ensure_tables()
		frappe.db.delete("Coffee Bin Setting", {"parent": "Coffee Settings"})
		frappe.clear_document_cache("Coffee Settings", "Coffee Settings")
		# only the drafts a test makes are in play
		for n in frappe.get_all("Drying Assignment", filters={"docstatus": 0}, pluck="name"):
			frappe.db.set_value("Drying Assignment", n, "docstatus", 2, update_modified=False)

	def tearDown(self):
		frappe.db.rollback()

	def fresh(self, da):
		return frappe.get_doc("Drying Assignment", da.name)

	def test_dry_run_posts_nothing(self):
		da = stuck([("T_A", "P1", 10), ("T_B", "P2", 10)], [("P1", 80, BIN)])
		before = qty("P1", BIN)
		entries = frappe.db.count("Stock Entry")
		r = cleanup_drafts.run(1)
		self.assertEqual(r["converted"][0]["da"], da.name)
		self.assertEqual(r["converted"][0]["trips"][0]["kg"], 80)
		self.assertEqual(frappe.db.count("Stock Entry"), entries)
		self.assertEqual(qty("P1", BIN), before)
		d = self.fresh(da)
		self.assertEqual(len(d.type_removals), 1)
		self.assertEqual(len(d.early_removals), 0)
		self.assertEqual(d.docstatus, 0)

	def test_converts_type_removals_to_trips(self):
		da = stuck([("T_A", "P1", 10), ("T_B", "P3", 10), ("T_B", "P2", 10)],
			[("P1", 80, BIN), ("P3", 90, BIN)], end_date=add_days(today(), -1))
		before = qty("P1", BIN)
		r = cleanup_drafts.run(0)
		self.assertEqual(r["skipped"], [])
		self.assertEqual([t["type"] for t in r["converted"][0]["trips"]], ["P1", "P3"])
		self.assertEqual({t["date"] for t in r["converted"][0]["trips"]}, {str(add_days(today(), -1))})
		self.assertEqual(r["left_on_tables"], [{"da": da.name, "type": "P2", "tables": ["T_B"]}])
		self.assertEqual(qty("P1", BIN), before + 80)
		d = self.fresh(da)
		self.assertEqual((d.docstatus, d.drying_status), (0, "In Progress"))
		self.assertEqual(len(d.type_removals), 0)
		self.assertEqual(len(d.early_removals), 2)
		s = still_on(d)
		self.assertEqual((s["P1"]["tables_on"], s["P3"]["tables_on"], s["P2"]["tables_on"]), ([], [], ["T_B"]))

	def test_same_type_twice_only_last_ticks_tables(self):
		da = stuck([("T_A", "P1", 10), ("T_B", "P1", 10)], [("P1", 40, BIN), ("P1", 50, BIN)])
		cleanup_drafts.run(0)
		d = self.fresh(da)
		self.assertEqual(d.docstatus, 1)  # everything off: closed itself
		self.assertEqual([r.emptied_tables for r in d.early_removals], ["", "T_A,T_B"])

	def test_all_types_removed_submits(self):
		da = stuck([("T_A", "P1", 10), ("T_B", "P3", 10)], [("P1", 80, BIN), ("P3", 90, BIN)])
		r = cleanup_drafts.run(0)
		self.assertEqual(r["left_on_tables"], [])
		d = self.fresh(da)
		self.assertEqual((d.docstatus, d.drying_status), (1, "Completed"))

	def test_empty_old_draft_deleted(self):
		da = make_da2([("T_A", "P1", 0)], start_date="2026-10-01")
		frappe.db.set_value("Drying Assignment", da.name, {"load_stock_entry": None, "total_initial_weight_kg": 0},
			update_modified=False)
		r = cleanup_drafts.run(1)
		self.assertEqual(r["deleted"], [da.name])
		self.assertTrue(frappe.db.exists("Drying Assignment", da.name))
		r = cleanup_drafts.run(0)
		self.assertEqual(r["deleted"], [da.name])
		self.assertFalse(frappe.db.exists("Drying Assignment", da.name))

	def test_failing_da_skipped_untouched(self):
		bad = stuck([("T_A", "P1", 10)], [("P1", 80, BIN)], end_date=add_days(today(), -5))  # dated before it started
		good = stuck([("T_B", "P3", 10)], [("P3", 90, BIN)])
		before = qty("P1", BIN)
		r = cleanup_drafts.run(0)
		self.assertEqual([s["da"] for s in r["skipped"]], [bad.name])
		self.assertTrue(r["skipped"][0]["reason"])
		d = self.fresh(bad)
		self.assertEqual((len(d.type_removals), len(d.early_removals), d.docstatus), (1, 0, 0))
		self.assertEqual(qty("P1", BIN), before)
		self.assertEqual(self.fresh(good).docstatus, 1)

	def test_stops_if_other_removal_modes_present(self):
		da = stuck([("T_A", "P1", 10)], [("P1", 80, BIN)])
		frappe.db.set_value("Drying Assignment", da.name, "full_batch_final_weight", 55, update_modified=False)
		with self.assertRaises(frappe.ValidationError):
			cleanup_drafts.run(0)
		self.assertEqual(len(self.fresh(da).type_removals), 1)

	def test_capacity_recheck_skipped(self):
		da = stuck([("T_A", "P1", 10), ("T_B", "P2", 10)], [("P1", 80, BIN)])
		frappe.db.set_value("Drying Table", "T_A", "capacity_debes", 5)  # coffee was placed before the cap
		frappe.db.set_value("Drying Table", "T_B", "capacity_debes", 5)
		r = cleanup_drafts.run(0)
		self.assertEqual(r["skipped"], [])
		self.assertEqual(len(self.fresh(da).early_removals), 1)

	def test_second_trip_failing_rolls_back_first(self):
		da = stuck([("T_A", "P1", 10), ("T_B", "P3", 10)], [("P1", 80, BIN), ("P3", 0, BIN)])
		before, entries = qty("P1", BIN), frappe.db.count("Stock Entry")
		r = cleanup_drafts.run(0)
		self.assertEqual([s["da"] for s in r["skipped"]], [da.name])
		self.assertTrue(r["skipped"][0]["reason"])
		self.assertEqual(r["converted"], [])
		self.assertEqual(frappe.db.count("Stock Entry"), entries)
		self.assertEqual(qty("P1", BIN), before)
		d = self.fresh(da)
		self.assertEqual((len(d.type_removals), len(d.early_removals), d.docstatus), (2, 0, 0))

	def test_trip_warnings_reported(self):
		stuck([("T_A", "P1", 10)], [("P1", 5000, BIN)])  # far more dry than the 100 kg wet
		r = cleanup_drafts.run(1)
		self.assertTrue(r["converted"][0]["trips"][0]["warnings"])
