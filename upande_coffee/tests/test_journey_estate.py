# Copyright (c) 2026, Upande and contributors
"""Estate journey steps follow Estate Sales lots: held, trucked, invoiced."""

import frappe
from frappe.tests import IntegrationTestCase

from upande_coffee.api import contractapi, journeyapi
from upande_coffee.sales.setup import after_migrate
from upande_coffee.tests.test_coffee_contracts import GRADE, _truck, buyer, estate_outturn, harvest_manager, make_lot


def row(**kw):
	r = {"docstatus": 1, "received_kg": 1000, "draft_loads": 0, "in_og_bin": 0, "clean_kg": 800,
		"draft_outturns": 0, "estate": True, "allocated": None, "held_kg": 0, "gone_kg": 0, "charges": None, "unbilled": 0}
	r.update(kw)
	return journeyapi._stage(r)


class TestEstateStage(IntegrationTestCase):
	def test_nothing_sold(self):
		self.assertEqual(row(), ("milled", "Allocate to a buyer"))

	def test_lots_held_wait_for_truck(self):
		self.assertEqual(row(held_kg=300), ("dispatch", "Deliver to the buyer"))

	def test_part_trucked_rest_unsold(self):
		self.assertEqual(row(gone_kg=300), ("dispatch", "Allocate to a buyer"))

	def test_all_trucked_not_invoiced(self):
		self.assertEqual(row(gone_kg=800, unbilled=1), ("dispatch", "Invoice the sale"))

	def test_all_trucked_and_invoiced(self):
		self.assertEqual(row(gone_kg=800), ("done", "Sold and invoiced"))

	def test_old_whole_outturn_allocation_still_delivers(self):
		self.assertEqual(row(allocated="Some Buyer"), ("dispatch", "Deliver to the buyer"))

	def test_outgrower_unchanged(self):
		self.assertEqual(row(estate=False), ("milled", "Bill the charges"))


class TestHeldByOutturn(IntegrationTestCase):
	def setUp(self):
		frappe.db.savepoint("journey_test")
		after_migrate()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="journey_test")

	def test_held_then_trucked(self):
		ot = estate_outturn()
		self.assertEqual(journeyapi._held_by_outturn([ot]), {})
		b = make_lot(ot, GRADE, 300)
		frappe.set_user(harvest_manager())
		so = contractapi.allocate(buyer(), "TEST-1", {GRADE: 4.5}, [{"batch": b, "kg": 200}])
		self.assertAlmostEqual(journeyapi._held_by_outturn([ot])[ot], 200)
		_truck(so, 120)
		self.assertAlmostEqual(journeyapi._held_by_outturn([ot])[ot], 80)
		self.assertEqual(journeyapi._held_by_outturn(["SOME-OTHER-OT"]), {})
