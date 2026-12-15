# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, flt, get_time, nowtime, today

from upande_coffee import parchment
from upande_coffee.post_harvest.takeoff import still_on, take_off, undo_trip

BIN = "BIN 1 - KL"


def item(ctype):
	return parchment.item_for_type(parchment.parchment_type_for(ctype))


def qty(ctype, warehouse):
	return flt(frappe.db.get_value("Bin", {"item_code": item(ctype), "warehouse": warehouse}, "actual_qty"), 3)


def tables_store():
	return frappe.db.get_single_value("Coffee Settings", "drying_tables_warehouse")


def ensure_tables():
	for name in ("T_A", "T_B"):
		if not frappe.db.exists("Drying Table", name):
			frappe.get_doc({"doctype": "Drying Table", "table_id": name, "capacity_debes": 200}).insert(
				ignore_mandatory=True)


def make_da2(rows, start_date=None):
	"""A draft Drying Assignment from [(table, coffee type, debes)]."""
	batch = frappe.db.get_value("Batch", {"item": frappe.db.get_single_value("Coffee Settings", "cherry_item")})
	da = frappe.get_doc({"doctype": "Drying Assignment", "batch": batch, "start_date": start_date or today(),
		"drying_status": "In Progress",
		"table_assignments": [{"drying_table": t, "coffee_type": c, "debes_quantity": d} for t, c, d in rows]})
	da.insert()
	return da


class IntegrationTestDryingTakeoff(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		ensure_tables()
		frappe.db.delete("Coffee Bin Setting", {"parent": "Coffee Settings"})  # bin type check off
		frappe.clear_document_cache("Coffee Settings", "Coffee Settings")

	def tearDown(self):
		frappe.db.rollback()

	def fresh(self, da):
		return frappe.get_doc("Drying Assignment", da.name)

	def test_partial_trip_moves_dry_into_bin_and_same_wet_out(self):
		da = make_da2([("T_A", "P1", 50), ("T_B", "P1", 50)])  # 500 + 500 kg wet
		bin_before, tables_before = qty("P1", BIN), qty("P1", tables_store())
		r = take_off(da.name, "P1", 300, BIN, [])
		self.assertEqual(qty("P1", BIN), bin_before + 300)
		self.assertEqual(qty("P1", tables_store()), tables_before - 300)
		self.assertEqual((r["wet_kg"], r["dry_kg"], r["closed_type"], r["warnings"]), (300, 300, False, []))
		self.assertEqual(still_on(self.fresh(da))["P1"]["remaining_wet"], 700)
		row = self.fresh(da).early_removals[0]
		self.assertEqual((row.drying_table or "", row.wet_kg, row.final_weight_kg, row.stock_entry),
			("", 300, 300, r["stock_entry"]))

	def test_closing_trip_takes_all_remaining_wet(self):
		da = make_da2([("T_A", "P1", 50), ("T_B", "P1", 50)])
		tables_before = qty("P1", tables_store())
		take_off(da.name, "P1", 300, BIN, [])
		r = take_off(da.name, "P1", 450, BIN, ["T_A", "T_B"])
		self.assertEqual(r["wet_kg"], 700)
		self.assertTrue(r["closed_type"])
		self.assertEqual(qty("P1", tables_store()), tables_before - 1000)  # all wet gone
		d = self.fresh(da)
		self.assertEqual(still_on(d)["P1"]["tables_on"], [])
		self.assertTrue(all(row.moved_to_bin for row in d.table_assignments))
		self.assertEqual(d.early_removals[1].emptied_tables, "T_A,T_B")
		self.assertEqual(frappe.db.get_value("Drying Table", "T_A", "status"), "Available")

	def test_trip_capped_at_remaining_wet(self):
		da = make_da2([("T_A", "P1", 50), ("T_B", "P1", 50)])
		r = take_off(da.name, "P1", 1200, BIN, [])
		self.assertEqual(r["wet_kg"], 1000)
		self.assertTrue(r["warnings"])  # dry > wet

	def test_refusals(self):
		da = make_da2([("T_A", "P1", 10), ("T_B", "P1", 10)])
		with self.assertRaises(frappe.ValidationError):  # type not loaded
			take_off(da.name, "P3", 10, BIN, [])
		with self.assertRaises(frappe.ValidationError):  # table not on this DA
			take_off(da.name, "P1", 10, BIN, ["T_Z"])
		take_off(da.name, "P1", 50, BIN, ["T_A"])
		with self.assertRaises(frappe.ValidationError):  # already emptied
			take_off(da.name, "P1", 10, BIN, ["T_A"])
		take_off(da.name, "P1", 50, BIN, ["T_B"])
		with self.assertRaises(frappe.ValidationError) as e:  # nothing left on any table
			take_off(da.name, "P1", 10, BIN, [])
		self.assertIn(da.name, str(e.exception))
		self.assertIn("already off", str(e.exception))
		other = make_da2([("T_A", "P1", 10)])
		frappe.db.set_value("Drying Assignment", other.name, "docstatus", 1)  # DA self-submit is not built yet
		with self.assertRaises(frappe.ValidationError):  # submitted DA
			take_off(other.name, "P1", 10, BIN, [])

	def test_two_types_on_one_table(self):
		da = make_da2([("T_A", "P-Lite", 10), ("T_A", "P3", 10)])
		take_off(da.name, "P3", 80, BIN, ["T_A"])
		d = self.fresh(da)
		self.assertEqual(still_on(d)["P-Lite"]["tables_on"], ["T_A"])
		self.assertEqual(still_on(d)["P3"]["tables_on"], [])
		self.assertEqual(frappe.db.get_value("Drying Table", "T_A", "status"), "Occupied")

	def test_trip_date_bounds(self):
		da = make_da2([("T_A", "P1", 10)], start_date=add_days(today(), -1))
		with self.assertRaises(frappe.ValidationError):
			take_off(da.name, "P1", 10, BIN, [], posting_date=add_days(today(), -2))
		with self.assertRaises(frappe.ValidationError):
			take_off(da.name, "P1", 10, BIN, [], posting_date=add_days(today(), 1))
		take_off(da.name, "P1", 10, BIN, [], posting_date=add_days(today(), -1))

	def test_undo_restores_stock_and_tables(self):
		da = make_da2([("T_A", "P1", 50), ("T_B", "P1", 50)])
		bin_before, tables_before = qty("P1", BIN), qty("P1", tables_store())
		r = take_off(da.name, "P1", 450, BIN, ["T_A"])
		self.assertEqual(undo_trip(da.name, r["stock_entry"]), {"ok": 1})
		self.assertEqual(frappe.db.get_value("Stock Entry", r["stock_entry"], "docstatus"), 2)
		self.assertEqual(qty("P1", BIN), bin_before)
		self.assertEqual(qty("P1", tables_store()), tables_before)
		d = self.fresh(da)
		self.assertIn("T_A", still_on(d)["P1"]["tables_on"])
		self.assertEqual(len(d.early_removals), 0)
		self.assertEqual(frappe.db.get_value("Drying Table", "T_A", "status"), "Occupied")

	def test_undo_newest_first(self):
		da = make_da2([("T_A", "P1", 50), ("T_B", "P1", 50)])
		first = take_off(da.name, "P1", 100, BIN, [])
		second = take_off(da.name, "P1", 100, BIN, ["T_A"])
		with self.assertRaises(frappe.ValidationError) as e:
			undo_trip(da.name, first["stock_entry"])
		self.assertIn(second["stock_entry"], str(e.exception))
		undo_trip(da.name, second["stock_entry"])
		undo_trip(da.name, first["stock_entry"])

	def test_bin_check_applies(self):
		settings = frappe.get_doc("Coffee Settings")
		settings.append("post_harvest_bins", {"warehouse": BIN, "parchment_type": "P3", "active": 1})
		settings.save(ignore_permissions=True)
		frappe.clear_document_cache("Coffee Settings", "Coffee Settings")
		da = make_da2([("T_A", "P1", 10)])
		with self.assertRaises(frappe.ValidationError):
			take_off(da.name, "P1", 10, BIN, [])

	def test_dry_bigger_than_remaining_with_nothing_left_posts_receipt(self):
		da = make_da2([("T_A", "P1", 10), ("T_B", "P1", 10)])  # 200 wet
		take_off(da.name, "P1", 300, BIN, [])  # capped: all 200 wet out, T_A and T_B still ticked on
		bin_before = qty("P1", BIN)
		r = take_off(da.name, "P1", 40, BIN, ["T_A"])
		self.assertEqual(r["wet_kg"], 0)
		self.assertEqual(frappe.db.get_value("Stock Entry", r["stock_entry"], "stock_entry_type"), "Material Receipt")
		self.assertEqual(qty("P1", BIN), bin_before + 40)

	def test_user_without_write_permission_is_refused(self):
		da = make_da2([("T_A", "P1", 10)])
		email = "takeoff-noperm@example.com"
		if not frappe.db.exists("User", email):
			frappe.get_doc({"doctype": "User", "email": email, "first_name": "NoPerm", "send_welcome_email": 0,
				"roles": [{"role": "Guest"}]}).insert(ignore_permissions=True)
		frappe.set_user(email)
		try:
			with self.assertRaises(frappe.PermissionError):
				take_off(da.name, "P1", 10, BIN, [])
		finally:
			frappe.set_user("Administrator")
		self.assertEqual(len(self.fresh(da).early_removals), 0)

	def test_trip_today_is_not_stamped_in_the_future(self):
		da = make_da2([("T_A", "P1", 10)])
		r = take_off(da.name, "P1", 10, BIN, [])
		at = frappe.db.get_value("Stock Entry", r["stock_entry"], "posting_time")
		self.assertLessEqual(get_time(at), get_time(nowtime()))
