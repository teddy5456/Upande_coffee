# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, flt, now_datetime, today

from upande_coffee.upande_coffee.report.bin_movements import bin_movements
from upande_coffee.upande_coffee.report.kg_per_debe_by_block import kg_per_debe_by_block
from upande_coffee.weighbridge.test_weighbridge_allocation import (
	BIN_TO_BIN,
	CHERRY,
	INTERNAL,
	P1,
	PREFIX,
	alloc,
	internal_customer,
	make_da,
	make_pickup,
	receive_into_bin,
)
from upande_coffee.weighbridge.test_weighbridge_auto import push_one
from upande_coffee.weighbridge.test_weighbridge_extras import _set_trip_links

BIN = "BIN 1 - KL"
TABLES = "Tables → storage bins"


def run_bins(view, **kw):
	return bin_movements.execute({"from_date": today(), "to_date": today(), "view": view, **kw})[1]


def day_row(bin=BIN):
	return next(r for r in run_bins("Daily balance", warehouse=bin) if r["bin"] == bin)


def two_block_pickup(a, b):
	pk = make_pickup(a)  # BLOCK BLK 1
	other = "BLOCK BLK 2 - KL"
	for _ in range(b):
		frappe.get_doc({"doctype": "Harvest Log", "harvester_id": "WB-TEST-PICKER", "block": other,
			"date": today()}).insert()
	pk.append("block_pickups", {"block": other, "bucket_count": b})
	pk.save()
	return pk


class IntegrationTestWeighbridgeReports(IntegrationTestCase):
	def setUp(self):
		from upande_coffee.weighbridge.setup import ensure_load_types

		frappe.set_user("Administrator")
		ensure_load_types()
		settings = frappe.get_doc("Sensor Settings")
		if not any(r.ticket_prefix == PREFIX for r in settings.scales):
			settings.append("scales", {"ticket_prefix": PREFIX, "title": "Coffee Test Bridge", "crops": "Coffee",
				"active": 1, "device_user": "Administrator"})
			settings.save(ignore_permissions=True)
		_set_trip_links(1)
		frappe.db.set_single_value("Coffee Settings", {
			"estate_customer": internal_customer(), "estate_order_item": "Coffee Grade AA"})

	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_document_cache("Sensor Settings", "Sensor Settings")
		frappe.clear_document_cache("Coffee Settings", "Coffee Settings")

	def test_daily_balance_adds_up(self):
		receive_into_bin(P1, BIN, 1000)
		da = make_da(["P1"])
		t = push_one(TABLES, 3500, 3000, {"location": BIN})  # net 500
		alloc(t, [{"coffee_type": "P1", "qty_kg": 500, "warehouse": BIN}], drying_assignment=da.name).submit()
		push_one(INTERNAL, 9000, 8800, {"location": BIN})  # net 200, auto
		row = day_row()
		self.assertEqual(flt(row["in_tables_kg"]), 500)
		self.assertEqual(flt(row["out_dry_mill_kg"]), 200)
		self.assertEqual(flt(row["other_kg"]), 1000)  # the receipt that seeded the bin
		self.assertEqual(flt(row["closing_kg"]), flt(row["opening_kg"]) + 500 + 1000 - 200)

	def test_awaiting_office_counts_unallocated_tables_tickets(self):
		push_one(TABLES, 3500, 3000, {"location": BIN})
		self.assertEqual(day_row()["awaiting_office"], 1)

	def test_bin_to_bin_shows_both_sides(self):
		receive_into_bin(P1, "BIN 6 - KL", 1000)
		push_one(BIN_TO_BIN, 3000, 2200, {"location": "BIN 6 - KL", "to_location": BIN})  # 800
		self.assertEqual(flt(day_row("BIN 6 - KL")["out_bin_kg"]), 800)
		self.assertEqual(flt(day_row(BIN)["in_bin_kg"]), 800)

	def test_dry_mill_trip_without_intake_flagged(self):
		t = push_one(INTERNAL, 9000, 8800, {"location": "BIN 9 - KL"})  # no stock: auto-allocation fails
		row = next(r for r in run_bins("Dry mill trips") if r["ticket"] == t)
		self.assertEqual((row["intake_status"], row["flag"], flt(row["net_kg"])), ("none", "no intake", 200))

	def test_dry_mill_trip_posted_intake_not_flagged(self):
		receive_into_bin(P1, BIN, 500)
		t = push_one(INTERNAL, 9000, 8800, {"location": BIN})
		row = next(r for r in run_bins("Dry mill trips") if r["ticket"] == t)
		self.assertEqual((row["intake_status"], flt(row["posted_kg"]), row["flag"]), ("posted", 200, ""))

	def test_unweighed_move_listed(self):
		from upande_coffee.stock import apply_coffee_defaults

		receive_into_bin(P1, BIN, 300)
		se = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Transfer", "company": "Kaitet Ltd.",
			"items": [{"item_code": P1, "qty": 50, "s_warehouse": BIN, "t_warehouse": "BIN 2 - KL", "uom": "Kilogram",
				"allow_zero_valuation_rate": 1, "basic_rate": 0}]})
		apply_coffee_defaults(se)
		se.insert(ignore_permissions=True)
		se.submit()
		rows = run_bins("Unweighed moves")
		self.assertEqual(flt(next(r for r in rows if r["voucher_no"] == se.name)["kg"]), 50)

	def test_weighed_move_not_listed_as_unweighed(self):
		receive_into_bin(P1, BIN, 500)
		t = push_one(INTERNAL, 9000, 8800, {"location": BIN})
		intake = frappe.db.get_value("Coffee Weighbridge Allocation", {"ticket": t}, "coffee_intake")
		se = frappe.db.get_value("Coffee Intake", intake, "intake_stock_entry")
		self.assertTrue(se)
		self.assertNotIn(se, [r["voucher_no"] for r in run_bins("Unweighed moves")])

	def test_kg_per_debe_single_block_column(self):
		single = make_pickup(10)
		push_one(CHERRY, 6000, 5000, {"records": [single.name]})  # 1000 kg / 10 debes
		two = two_block_pickup(10, 10)
		push_one(CHERRY, 6000, 4000, {"records": [two.name]})  # 2000 kg: 1000 per block
		res = kg_per_debe_by_block.execute({"from_date": today(), "to_date": today()})
		rows, summary = res[1], res[4]
		r1 = next(r for r in rows if r["block"] == "BLOCK BLK 1 - KL")
		self.assertEqual((flt(r1["kg"]), flt(r1["debes"]), r1["trips"], r1["single_block_trips"]), (2000, 20, 2, 1))
		self.assertEqual(flt(r1["kg_per_debe"]), 100)
		self.assertEqual(flt(r1["single_block_kg_per_debe"]), 100)
		r2 = next(r for r in rows if r["block"] == "BLOCK BLK 2 - KL")
		self.assertEqual((r2["trips"], r2["single_block_trips"]), (1, 0))
		self.assertFalse(r2["single_block_kg_per_debe"])
		self.assertTrue(summary)

	def test_opening_kg_is_stock_before_from_date(self):
		from upande_coffee.stock import apply_coffee_defaults

		se = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "company": "Kaitet Ltd.",
			"set_posting_time": 1, "posting_date": add_days(today(), -3),
			"items": [{"item_code": P1, "qty": 700, "t_warehouse": BIN, "uom": "Kilogram",
				"allow_zero_valuation_rate": 1, "basic_rate": 0}]})
		apply_coffee_defaults(se)
		se.insert(ignore_permissions=True)
		se.submit()
		base = {"from_date": add_days(today(), -3), "to_date": today(), "view": "Daily balance", "warehouse": BIN}
		first = bin_movements.execute(base)[1]
		later = bin_movements.execute({**base, "from_date": add_days(today(), -2)})[1]
		on_day = next(r for r in first if str(r["date"]) == str(add_days(today(), -3)))
		self.assertEqual(flt(on_day["closing_kg"] - on_day["opening_kg"]), 700)
		self.assertTrue(later)
		self.assertEqual(flt(later[0]["opening_kg"]), flt(on_day["closing_kg"]))

	def _draft_intake_trip(self):
		receive_into_bin(P1, BIN, 500)
		t = push_one(INTERNAL, 9000, 8800, {"location": BIN})  # auto-posted intake
		intake = frappe.db.get_value("Coffee Weighbridge Allocation", {"ticket": t}, "coffee_intake")
		return t, intake

	def test_kg_differs_flag(self):
		t, intake = self._draft_intake_trip()
		frappe.db.set_value("Coffee Intake Item", {"parent": intake}, "qty_kg", 150)
		row = next(r for r in run_bins("Dry mill trips") if r["ticket"] == t)
		self.assertEqual((flt(row["posted_kg"]), row["flag"]), (150, "kg differs"))

	def test_draft_over_one_day_flag(self):
		t, intake = self._draft_intake_trip()
		frappe.db.set_value("Coffee Intake", intake, "docstatus", 0)
		self.assertEqual(next(r for r in run_bins("Dry mill trips") if r["ticket"] == t)["flag"], "")
		frappe.db.set_value("Weighbridge Ticket", t, "created_at", add_days(now_datetime(), -2))
		row = next(r for r in run_bins("Dry mill trips") if r["ticket"] == t)
		self.assertEqual((row["intake_status"], row["flag"]), ("draft", "draft over 1 day"))

	def test_unticketed_removal_kg_goes_to_other(self):
		da = make_da(["P1"])
		from upande_coffee.post_harvest.takeoff import take_off

		# a trip with no weighbridge ticket; it empties the only table, so the DA closes itself
		take_off(da.name, "P1", 300, BIN, [da.table_assignments[0].drying_table])
		row = day_row()
		self.assertEqual((flt(row["in_tables_kg"]), flt(row["other_kg"])), (0, 300))

	# --- final fix wave
	def test_bagged_dry_mill_trip_not_flagged(self):
		# I2: the intake books the net of the bags; the trip is compared on what was weighed.
		from upande_coffee.post_harvest.trips import bag_tare

		receive_into_bin(P1, BIN, 500)
		t = push_one(INTERNAL, 9000, 8800, {"location": BIN}, bags=10)  # 200 kg weighed in 10 bags
		row = next(r for r in run_bins("Dry mill trips") if r["ticket"] == t)
		book = flt(200 - 10 * bag_tare(), 3)
		self.assertEqual((row["intake_status"], flt(row["posted_kg"]), row["flag"]), ("posted", 200, ""))
		self.assertEqual((flt(row["book_kg"]), flt(row["gain_loss_kg"])), (book, 0))

	def test_kg_per_debe_single_block_is_per_trip(self):
		# I3: two one-block pickups of different blocks on one truck are not a single-block trip.
		other = "BLOCK BLK 2 - KL"
		a = make_pickup(10)  # BLOCK BLK 1
		for _ in range(10):
			frappe.get_doc({"doctype": "Harvest Log", "harvester_id": "WB-TEST-PICKER", "block": other,
				"date": today()}).insert()
		b = frappe.get_doc({"doctype": "Harvest Pickup", "date": today(),
			"block_pickups": [{"block": other, "bucket_count": 10}]}).insert()
		push_one(CHERRY, 6000, 4000, {"records": [a.name, b.name]})  # one truck, 2000 kg
		c, d = make_pickup(5), make_pickup(5)
		push_one(CHERRY, 6000, 5000, {"records": [c.name, d.name]})  # one truck, two pickups, one block
		rows = kg_per_debe_by_block.execute({"from_date": today(), "to_date": today()})[1]
		r1 = next(r for r in rows if r["block"] == "BLOCK BLK 1 - KL")
		self.assertEqual((r1["trips"], r1["single_block_trips"]), (2, 1))
		self.assertEqual(flt(r1["single_block_kg_per_debe"]), 100)  # 1000 kg over 10 debes, the clean trip only
		r2 = next(r for r in rows if r["block"] == other)
		self.assertEqual((r2["trips"], r2["single_block_trips"]), (1, 0))

	def test_renamed_load_types_still_reported(self):
		# I8: Bin Movements finds its load types by next step, not by name.
		settings = frappe.get_doc("Sensor Settings")
		for r in settings.load_types:
			if r.load_type == INTERNAL:
				r.load_type = "Parchment to dry mill"
			if r.load_type == TABLES:
				r.load_type = "Off the tables"
		settings.save(ignore_permissions=True)
		frappe.clear_document_cache("Sensor Settings", "Sensor Settings")
		t = push_one("Parchment to dry mill", 9000, 8800, {"location": "BIN 9 - KL"})  # no stock: waits
		self.assertIn(t, [r["ticket"] for r in run_bins("Dry mill trips")])
		push_one("Off the tables", 3500, 3000, {"location": BIN})
		self.assertEqual(day_row()["awaiting_office"], 1)
