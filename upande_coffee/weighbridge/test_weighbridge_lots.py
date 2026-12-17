# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Coffee type from bin stock, the dry-mill outturn lot the operator picks, and the
lot an allocation writes onto its ticket (spec 2026-12-17-weighbridge-type-grade-lot)."""

from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import today

from upande_coffee.post_harvest import bins
from upande_coffee.weighbridge import lots
from upande_coffee.weighbridge.test_weighbridge_allocation import (
	BIN_TO_BIN,
	DISPATCH,
	INTERNAL,
	P1,
	PREFIX,
	alloc,
	ensure_customer,
	internal_customer,
	receive_into_bin,
)
from upande_coffee.weighbridge import test_weighbridge_auto as auto_tests
from upande_coffee.weighbridge.test_weighbridge_auto import (
	OUTGROWER,
	allocation_for,
	push,
	ticket,
	ticket_item,
)

P2 = "Coffee Parchment-P2"
FREE_BIN = "BIN 8 - KL"  # no fixed type on the test site's Bins table


def make_order(customer, lot=None):
	so = frappe.get_doc({"doctype": "Sales Order", "customer": customer, "company": "Kaitet Ltd.",
		"transaction_date": today(), "delivery_date": today(),
		"items": [{"item_code": "Coffee Grade AA", "qty": 1, "rate": 0,
			"warehouse": frappe.db.get_single_value("Coffee Settings", "milled_store_warehouse")}]})
	so.flags.ignore_mandatory = True
	so.custom_outturn_number = lot or f"T{frappe.generate_hash(length=7).upper()}"
	so.insert()
	so.submit()
	return so


def push_with(load_type, first, second, links, batch="", item="", party_name="", bags=0):
	row = ticket_item(load_type, first, second, links, party_name=party_name, bags=bags)
	row["data"].update(batch=batch, item=item)
	return push(row)[0]


def lot_list():
	s = frappe.get_doc("Sensor Settings")
	return [r.value for r in s.list_values if r.list == "batch" and r.crop == "Coffee"]


class IntegrationTestWeighbridgeLots(IntegrationTestCase):
	# same site set-up as the auto tests (not imported by name, so they do not run twice)
	setUp = auto_tests.IntegrationTestWeighbridgeAuto.setUp
	tearDown = auto_tests.IntegrationTestWeighbridgeAuto.tearDown
	assert_auto = auto_tests.IntegrationTestWeighbridgeAuto.assert_auto

	# --- bin type from stock
	def test_bin_item_fixed_type_wins(self):
		receive_into_bin(P2, "BIN 1 - KL", 10)  # BIN 1 is a fixed P1 bin on the test site
		self.assertEqual(bins.bin_item("BIN 1 - KL"), P1)

	def test_bin_item_single_type_from_stock(self):
		with mock.patch.object(bins, "held_kg", return_value={P2: 1200.0}):
			self.assertEqual(bins.bin_item(FREE_BIN), P2)

	def test_bin_item_mixed_throws(self):
		with mock.patch.object(bins, "held_kg", return_value={P1: 22160.0, P2: 4420.0}):
			with self.assertRaises(frappe.ValidationError) as e:
				bins.bin_item(FREE_BIN)
		self.assertIn("P1 22,160 kg", str(e.exception))
		self.assertIn("P2 4,420 kg", str(e.exception))

	def test_bin_item_empty_throws(self):
		with mock.patch.object(bins, "held_kg", return_value={}):
			self.assertRaisesRegex(frappe.ValidationError, "no parchment", bins.bin_item, FREE_BIN)

	# --- dry-mill lot
	def test_dry_mill_auto_uses_ticket_lot_and_bin_stock_type(self):
		so = make_order(internal_customer())
		receive_into_bin(P2, FREE_BIN, 3000)
		t = push_with(INTERNAL, 7000, 4000, {"location": FREE_BIN}, batch=so.custom_outturn_number)
		d = allocation_for(t)
		self.assert_auto(d)
		self.assertEqual((d.sales_order, d.outturn, d.ticket_lot_written), (so.name, so.custom_outturn_number, 0))
		intake = frappe.get_doc("Coffee Intake", d.coffee_intake)
		self.assertEqual((intake.items[0].parchment_type, intake.items[0].source_warehouse), (P2, FREE_BIN))
		self.assertEqual(frappe.db.get_value("Weighbridge Ticket", t, "batch"), so.custom_outturn_number)

	def test_dry_mill_auto_mixed_bin_flags(self):
		so = make_order(internal_customer())
		receive_into_bin(P1, FREE_BIN, 1000)
		receive_into_bin(P2, FREE_BIN, 1000)
		t = push_with(INTERNAL, 5000, 4000, {"location": FREE_BIN}, batch=so.custom_outturn_number)
		self.assertIsNone(allocation_for(t))
		self.assertRegex(ticket(t).allocation_flag, r"^To check: BIN 8 - KL holds P\d .*choose the type")

	def test_dry_mill_auto_without_lot_flags(self):
		frappe.db.set_single_value("Coffee Settings", "estate_order_item", "")
		receive_into_bin(P2, FREE_BIN, 2000)
		t = push_with(INTERNAL, 5000, 4000, {"location": FREE_BIN})
		self.assertIsNone(allocation_for(t))
		self.assertEqual(ticket(t).allocation_flag,
			"To check: no outturn lot on the ticket: pick it at the weighbridge or allocate by hand")

	def test_dry_mill_lot_of_an_outgrower_refused(self):
		so = make_order(ensure_customer("WB Lots Outgrower"))
		receive_into_bin(P2, FREE_BIN, 2000)
		t = push_with(INTERNAL, 5000, 4000, {"location": FREE_BIN}, batch=so.custom_outturn_number)
		self.assertIsNone(allocation_for(t))
		self.assertIn("not the estate's", ticket(t).allocation_flag)

	# --- the lot list
	def test_open_estate_lots_newest_first_excludes_closed_and_outgrower(self):
		est = internal_customer()
		old, new = make_order(est), make_order(est)
		outgrower = make_order(ensure_customer("WB Lots Outgrower"))
		closed = make_order(est)
		closed.update_status("Closed")
		got = lots.open_estate_lots(limit=50)
		self.assertLess(got.index(new.custom_outturn_number), got.index(old.custom_outturn_number))
		self.assertNotIn(outgrower.custom_outturn_number, got)
		self.assertNotIn(closed.custom_outturn_number, got)

	def test_estate_order_change_rewrites_lot_list(self):
		so = make_order(internal_customer())
		self.assertIn(so.custom_outturn_number, lot_list())
		rule = next(r for r in frappe.get_doc("Sensor Settings").list_rules if r.list == "batch")
		self.assertEqual(rule.only_listed, 1)
		so.reload()
		so.update_status("Closed")  # a close is a db_set: on_change still runs
		self.assertNotIn(so.custom_outturn_number, lot_list())

	def test_outgrower_order_leaves_lot_list_alone(self):
		before = lot_list()
		make_order(ensure_customer("WB Lots Outgrower"))
		self.assertEqual(lot_list(), before)

	def test_sync_failure_does_not_block_order(self):
		errors = frappe.db.count("Error Log", {"method": "Weighbridge outturn lot list sync failed"})
		with mock.patch.object(lots, "_sync", side_effect=RuntimeError("settings broken")):
			so = make_order(internal_customer())
		self.assertEqual(so.docstatus, 1)
		self.assertGreater(frappe.db.count("Error Log", {"method": "Weighbridge outturn lot list sync failed"}), errors)

	# --- lot onto the ticket
	def test_outgrower_lot_written_to_ticket_and_cancel_clears(self):
		cust = ensure_customer("WB Lots Outgrower")
		so = make_order(cust)
		t = push_with(OUTGROWER, 4000, 3000, {"booking": so.name}, party_name=cust)
		d = allocation_for(t)
		self.assert_auto(d)
		self.assertEqual((d.outturn, d.ticket_lot_written), (so.custom_outturn_number, 1))
		self.assertEqual(frappe.db.get_value("Weighbridge Ticket", t, "batch"), so.custom_outturn_number)
		d.cancel()
		self.assertEqual(frappe.db.get_value("Weighbridge Ticket", t, "batch") or "", "")

	def test_dispatch_outturn_from_dn_batches(self):
		pairs = [("12EM0012-Coffee Grade AA", "Coffee Grade AA"), ("12EM0005-Coffee Grade AB", "Coffee Grade AB"),
			("12EM0012-Coffee Grade PB", "Coffee Grade PB")]
		with mock.patch.object(lots, "_dn_batches", return_value=pairs):
			self.assertEqual(lots.outturn_for(frappe._dict(delivery_note="X")), "12EM0005, 12EM0012")
		self.assertEqual(lots.outturn_for(frappe._dict()), "")

	def test_dispatch_grade_not_on_dn_warns(self):
		cust = ensure_customer("WB Test Buyer")
		dn = frappe.get_doc({"doctype": "Delivery Note", "customer": cust, "company": "Kaitet Ltd.",
			"posting_date": today(), "set_warehouse": frappe.db.get_single_value("Coffee Settings", "milled_store_warehouse"),
			"items": [{"item_code": "Coffee Grade AA", "qty": 600, "rate": 1}]})
		dn.flags.ignore_mandatory = True
		dn.insert()
		t = push_with(DISPATCH, 5000, 5600, {}, item="Coffee Grade AB", party_name=cust)
		frappe.local.message_log = []
		d = alloc(t, [], delivery_note=dn.name)  # warned, not blocked
		self.assertTrue(d.name)
		self.assertTrue(any("Coffee Grade AB" in str(m) for m in frappe.local.message_log))

	def test_bin_to_bin_type_from_source_stock(self):
		receive_into_bin(P2, FREE_BIN, 900)
		t = push_with(BIN_TO_BIN, 3000, 2200, {"location": FREE_BIN, "to_location": "BIN 9 - KL"})  # net 800
		d = allocation_for(t)
		self.assert_auto(d)
		self.assertEqual(d.rows[0].parchment_type, P2)

	# --- review fixes
	def test_legacy_generic_parchment_does_not_make_a_bin_mixed(self):
		legacy = frappe.db.get_single_value("Coffee Settings", "parchment_item")
		with mock.patch.object(bins, "held_kg", return_value={legacy: 300.0, P2: 1200.0}):
			self.assertEqual(bins.bin_item(FREE_BIN), P2)
		with mock.patch.object(bins, "held_kg", return_value={legacy: 300.0}):
			self.assertEqual(bins.bin_item(FREE_BIN), legacy)

	def test_no_estate_customer_no_lot_list(self):
		before = lot_list()
		frappe.db.set_single_value("Coffee Settings", "estate_customer", "")
		self.assertEqual(lots.open_estate_lots(), [])
		make_order(internal_customer())
		self.assertEqual(lot_list(), before)

	def test_sync_failure_leaves_no_popup(self):
		def boom():
			frappe.msgprint("Sensor Settings broken", raise_exception=frappe.ValidationError)
		frappe.local.message_log = []
		with mock.patch.object(lots, "_sync", side_effect=boom):
			make_order(internal_customer())
		self.assertFalse(any("Sensor Settings broken" in str(m) for m in frappe.local.message_log))

	def test_site_without_dry_mill_load_type_untouched(self):
		before = frappe.get_doc("Sensor Settings").as_dict()
		with mock.patch.object(lots, "_lot_crops", return_value=[]):
			lots.sync_lot_list()
		after = frappe.get_doc("Sensor Settings")
		self.assertEqual(len(after.list_values), len(before["list_values"]))
		self.assertEqual(len(after.list_rules), len(before["list_rules"]))

	# --- operator-picked grade (PC 1.3.0)
	def test_bin_item_operator_grade_in_mixed_bin(self):
		with mock.patch.object(bins, "held_kg", return_value={P1: 22160.0, P2: 4420.0}):
			self.assertEqual(bins.bin_item(FREE_BIN, P2), P2)

	def test_bin_item_operator_grade_not_held_throws(self):
		with mock.patch.object(bins, "held_kg", return_value={P1: 500.0}):
			self.assertRaisesRegex(frappe.ValidationError, "operator picked P2 but BIN 8 - KL holds P1",
				bins.bin_item, FREE_BIN, P2)

	def test_bin_item_operator_grade_against_fixed_bin(self):
		self.assertRaisesRegex(frappe.ValidationError, "is a P1 bin", bins.bin_item, "BIN 1 - KL", P2)
		self.assertEqual(bins.bin_item("BIN 1 - KL", P1), P1)

	def test_single_item(self):
		with mock.patch.object(bins, "held_kg", return_value={P2: 10.0}):
			self.assertEqual(bins.single_item(FREE_BIN), P2)
		with mock.patch.object(bins, "held_kg", return_value={P1: 10.0, P2: 10.0}):
			self.assertEqual(bins.single_item(FREE_BIN), "")
		self.assertEqual(bins.single_item("BIN 1 - KL"), P1)

	def test_dry_mill_auto_mixed_bin_uses_operator_grade(self):
		so = make_order(internal_customer())
		receive_into_bin(P1, FREE_BIN, 1000)
		receive_into_bin(P2, FREE_BIN, 1000)
		t = push_with(INTERNAL, 5000, 4500, {"location": FREE_BIN}, batch=so.custom_outturn_number, item=P2)
		d = allocation_for(t)
		self.assert_auto(d)
		self.assertEqual(d.rows[0].parchment_type, P2)

	def test_bin_to_bin_operator_grade_not_held_flags(self):
		receive_into_bin(P1, FREE_BIN, 900)
		t = push_with(BIN_TO_BIN, 3000, 2200, {"location": FREE_BIN, "to_location": "BIN 9 - KL"}, item=P2)
		self.assertIsNone(allocation_for(t))
		self.assertRegex(ticket(t).allocation_flag, r"^To check: the operator picked P2")
