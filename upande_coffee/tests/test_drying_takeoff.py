# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, flt, get_time, nowtime, today

from upande_coffee import parchment
from upande_coffee.api import post_harvest, stockflowapi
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
		da = make_da2([("T_A", "P1", 10), ("T_B", "P1", 10), ("T_B", "P2", 10)])
		with self.assertRaises(frappe.ValidationError):  # type not loaded
			take_off(da.name, "P3", 10, BIN, [])
		with self.assertRaises(frappe.ValidationError):  # table not on this DA
			take_off(da.name, "P1", 10, BIN, ["T_Z"])
		take_off(da.name, "P1", 50, BIN, ["T_A"])
		with self.assertRaises(frappe.ValidationError):  # already emptied
			take_off(da.name, "P1", 10, BIN, ["T_A"])
		take_off(da.name, "P1", 50, BIN, ["T_B"])
		with self.assertRaises(frappe.ValidationError) as e:  # nothing of P1 left on any table (P2 still is)
			take_off(da.name, "P1", 10, BIN, [])
		self.assertIn(da.name, str(e.exception))
		self.assertIn("already off", str(e.exception))
		other = make_da2([("T_A", "P1", 10)])
		take_off(other.name, "P1", 10, BIN, ["T_A"])  # empties its only table: the DA submits itself
		with self.assertRaisesRegex(frappe.ValidationError, "already submitted"):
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

	def test_last_trip_submits_da_without_new_entry(self):
		da = make_da2([("T_A", "P1", 50)])
		r = take_off(da.name, "P1", 400, BIN, ["T_A"])
		d = self.fresh(da)
		self.assertTrue(r["closed_assignment"])
		self.assertEqual((d.docstatus, d.drying_status, d.completed_drying), (1, "Completed", 1))
		self.assertEqual(str(d.end_date), today())
		self.assertFalse(d.linked_repack_entry)
		self.assertEqual(len([r.stock_entry for r in d.early_removals] + [d.load_stock_entry]), 2)  # trip + load only
		self.assertEqual(frappe.db.get_value("Drying Table", "T_A", "status"), "Available")

	def test_trip_totals_and_yield_on_the_da(self):
		da = make_da2([("T_A", "P1", 50)])
		take_off(da.name, "P1", 100, BIN, [])
		d = self.fresh(da)
		self.assertEqual(flt(d.total_final_weight_kg), 100)
		take_off(da.name, "P1", 150, BIN, ["T_A"])
		d = self.fresh(da)
		self.assertEqual(d.docstatus, 1)
		self.assertEqual(flt(d.total_final_weight_kg), 250)
		self.assertAlmostEqual(flt(d.yield_percentage), 250 / d.total_initial_weight_kg * 100, 3)
		self.assertAlmostEqual(flt(d.milling_loss_kg), d.total_initial_weight_kg - 250, 3)

	def test_totals_after_undo_trip(self):
		da = make_da2([("T_A", "P1", 50), ("T_B", "P1", 50)])
		take_off(da.name, "P1", 100, BIN, ["T_A"])
		r = take_off(da.name, "P1", 60, BIN, [])
		undo_trip(da.name, r["stock_entry"])
		d = self.fresh(da)
		self.assertEqual(flt(d.total_final_weight_kg), 100)
		self.assertAlmostEqual(flt(d.yield_percentage), 100 / d.total_initial_weight_kg * 100, 3)

	def test_partial_trip_does_not_close(self):
		da = make_da2([("T_A", "P1", 50)])
		r = take_off(da.name, "P1", 100, BIN, [])
		self.assertFalse(r["closed_assignment"])
		self.assertEqual(self.fresh(da).docstatus, 0)
		self.assertEqual(self.fresh(da).drying_status, "In Progress")

	def test_cancel_submitted_da_reverses_all_trips(self):
		bin_before, tables_before = qty("P1", BIN), qty("P1", tables_store())
		da = make_da2([("T_A", "P1", 50), ("T_B", "P1", 50)])
		take_off(da.name, "P1", 300, BIN, ["T_A"])
		take_off(da.name, "P1", 600, BIN, ["T_B"])
		d = self.fresh(da)
		self.assertEqual(d.docstatus, 1)
		entries = [r.stock_entry for r in d.early_removals] + [d.load_stock_entry]
		d.cancel()
		self.assertEqual([frappe.db.get_value("Stock Entry", e, "docstatus") for e in entries], [2, 2, 2])
		self.assertEqual((qty("P1", BIN), qty("P1", tables_store())), (bin_before, tables_before))

	def test_manual_submit_refused_while_coffee_on_tables(self):
		da = make_da2([("T_A", "P1", 50)])
		with self.assertRaisesRegex(frappe.ValidationError, "still on"):
			da.submit()

	def test_completed_status_does_not_free_tables(self):
		da = make_da2([("T_A", "P1", 50)])
		frappe.db.set_value("Drying Assignment", da.name, "drying_status", "Completed")
		from upande_coffee.upande_coffee.doctype.drying_assignment.drying_assignment import (
			_debes_on_table, _refresh_drying_table, table_contents)
		_refresh_drying_table("T_A")
		self.assertEqual(frappe.db.get_value("Drying Table", "T_A", "status"), "Occupied")
		self.assertEqual(_debes_on_table("T_A"), 50)
		self.assertEqual([a["assignment"] for a in table_contents("T_A")["assignments"]], [da.name])

	def test_rows_locked_once_trips_exist(self):
		da = make_da2([("T_A", "P1", 50), ("T_B", "P1", 50)])
		take_off(da.name, "P1", 100, BIN, [])
		d = self.fresh(da)
		load_before = d.load_stock_entry
		d.table_assignments[0].debes_quantity = 40
		d.table_assignments[0].initial_weight_kg = 0
		with self.assertRaises(frappe.ValidationError):
			d.save()
		self.assertEqual(self.fresh(da).load_stock_entry, load_before)
		self.assertEqual(frappe.db.get_value("Stock Entry", load_before, "docstatus"), 1)

	def test_moved_table_row_cannot_change(self):
		da = make_da2([("T_A", "P1", 50), ("T_B", "P1", 50)])
		take_off(da.name, "P1", 100, BIN, ["T_A"])
		d = self.fresh(da)
		d.table_assignments[0].debes_quantity = 60
		with self.assertRaisesRegex(frappe.ValidationError, "already came off"):
			d.save()

	def test_shared_table_stays_for_other_da(self):
		a = make_da2([("T_A", "P1", 50)])
		b = make_da2([("T_A", "P1", 30)])
		take_off(a.name, "P1", 500, BIN, ["T_A"])
		self.assertEqual(self.fresh(a).docstatus, 1)
		self.assertEqual(frappe.db.get_value("Drying Table", "T_A", "status"), "Occupied")
		self.assertEqual(frappe.db.get_value("Drying Table", "T_A", "current_debes"), 30)


	def _over_full_small_table(self):
		"""Live 12-17: table 82 (cap 50) held 19 from one batch + 32 from another = 51."""
		if not frappe.db.exists("Drying Table", "T_SMALL"):
			frappe.get_doc({"doctype": "Drying Table", "table_id": "T_SMALL", "capacity_debes": 50}).insert(
				ignore_mandatory=True)
		frappe.db.set_value("Drying Table", "T_SMALL", "capacity_debes", 50)
		a = make_da2([("T_SMALL", "P3", 19), ("T_A", "P1", 60)])
		b = make_da2([("T_SMALL", "P1", 20)])
		frappe.db.set_value("Drying Table Entry", b.table_assignments[0].name, "debes_quantity", 32)
		return a, b

	def test_take_off_elsewhere_not_blocked_by_an_over_full_table(self):
		a, b = self._over_full_small_table()
		r = take_off(a.name, "P1", 200, BIN, ["T_A"])
		self.assertTrue(r["stock_entry"])
		undo_trip(a.name, r["stock_entry"])  # undo re-saves the same rows: also not a new placement
		d = self.fresh(a)
		d.save()  # a plain re-save of the batch

	def test_more_debes_on_a_full_table_still_refused(self):
		a, b = self._over_full_small_table()
		d = self.fresh(a)
		d.table_assignments[0].debes_quantity = 20
		with self.assertRaisesRegex(frappe.ValidationError, "holds 32 of its 50 debes from other batches, so only 18 are free, but row 1 puts 20 on it"):
			d.save()
		with self.assertRaisesRegex(frappe.ValidationError, "T_SMALL already holds 51"):
			make_da2([("T_SMALL", "P3", 1)])

	def test_less_debes_on_a_full_table_allowed(self):
		a, b = self._over_full_small_table()
		d = self.fresh(a)
		d.table_assignments[0].debes_quantity = 10
		d.table_assignments[0].initial_weight_kg = 0
		d.save()

	def test_tables_payload_board_fields(self):
		da = make_da2([("T_A", "P1", 50), ("T_B", "P1", 50)])
		take_off(da.name, "P1", 300, BIN, ["T_A"])
		rows = {r["table"]: r for r in post_harvest.tables()}
		self.assertEqual(rows["T_A"]["off_today"][0]["bin"], BIN)
		self.assertEqual(rows["T_A"]["off_today"][0]["dry_kg"], 300)
		self.assertEqual(rows["T_A"]["debes"], 0)
		self.assertTrue(rows["T_B"]["coming_off"])
		self.assertFalse(rows["T_A"]["coming_off"])
		self.assertEqual(rows["T_B"]["wet_kg"], 500)
		s = post_harvest.tables_summary()
		self.assertGreaterEqual(s["dry_into_bins_today_kg"], 300)
		self.assertGreaterEqual(s["tables_with_coffee"], 1)
		self.assertGreaterEqual(s["wet_on_tables_kg"], 500)

	def test_over_limit_uses_setting(self):
		da = make_da2([("T_A", "P1", 50)])
		frappe.db.set_value("Drying Assignment", da.name, "start_date", add_days(today(), -22))  # stock loaded today
		for days, expect in ((21, True), (30, False)):
			frappe.db.set_single_value("Coffee Settings", "flag_table_after_days", days)
			frappe.clear_document_cache("Coffee Settings", "Coffee Settings")
			rows = {r["table"]: r for r in post_harvest.tables()}
			self.assertEqual(rows["T_A"]["over_limit"], expect)
			self.assertEqual(post_harvest.tables_summary()["tables_over_limit"], sum(1 for r in rows.values() if r["over_limit"]))

	def test_stockflowapi_take_off_and_undo_trip(self):
		da = make_da2([("T_A", "P1", 50)])
		r = stockflowapi.take_off(da.name, "P1", 400, BIN, ["T_A"])
		self.assertTrue(r["closed_assignment"])
		self.assertEqual(self.fresh(da).docstatus, 1)
		stockflowapi.undo_trip(da.name, r["stock_entry"])
		back = self.fresh(da)
		self.assertEqual((back.docstatus, back.drying_status), (0, "In Progress"))
		self.assertEqual(still_on(back)["P1"]["tables_on"], ["T_A"])

	def test_reopen_restores_stock_and_occupancy(self):
		da = make_da2([("T_A", "P1", 50)])
		bin_before, tables_before = qty("P1", BIN), qty("P1", tables_store())
		r = take_off(da.name, "P1", 400, BIN, ["T_A"])
		self.assertEqual(self.fresh(da).docstatus, 1)
		undo_trip(da.name, r["stock_entry"])
		self.assertEqual((qty("P1", BIN), qty("P1", tables_store())), (bin_before, tables_before))
		self.assertEqual(frappe.db.get_value("Drying Table", "T_A", "status"), "Occupied")
		self.assertTrue(frappe.db.exists("Comment", {"reference_doctype": "Drying Assignment",
			"reference_name": da.name, "content": ["like", "Reopened%"]}))

	def test_legacy_submitted_da_is_not_reopened(self):
		da = make_da2([("T_A", "P1", 50)])
		r = take_off(da.name, "P1", 400, BIN, ["T_A"])
		frappe.db.set_value("Drying Assignment", da.name, "repack_created", 1)
		with self.assertRaisesRegex(frappe.ValidationError, "old way"):
			undo_trip(da.name, r["stock_entry"])
		self.assertEqual(self.fresh(da).docstatus, 1)

	def test_non_newest_trip_on_closed_da_is_refused(self):
		da = make_da2([("T_A", "P1", 50), ("T_B", "P1", 50)])
		first = take_off(da.name, "P1", 300, BIN, ["T_A"])
		take_off(da.name, "P1", 600, BIN, ["T_B"])
		with self.assertRaisesRegex(frappe.ValidationError, "undo that trip first"):
			undo_trip(da.name, first["stock_entry"])
		self.assertEqual(self.fresh(da).docstatus, 1)

	def test_public_undo_refuses_a_weighbridge_trip(self):
		da = make_da2([("T_A", "P1", 50), ("T_B", "P1", 50)])
		r = take_off(da.name, "P1", 300, BIN, [])
		frappe.db.set_value("Drying Early Removal", {"parent": da.name}, "weighbridge_ticket", "TCW-XYZ")
		with self.assertRaisesRegex(frappe.ValidationError, "Cancel the weighbridge allocation"):
			undo_trip(da.name, r["stock_entry"])
		self.assertEqual(frappe.db.get_value("Stock Entry", r["stock_entry"], "docstatus"), 1)
