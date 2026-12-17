# Copyright (c) 2026, Upande and contributors
"""The parchment milled on an outturn must be what arrived for its booking:
not more (charged and used up from the dry mill), and not less, which happens
when the booked weight is typed instead of the received one (09EM0006)."""

from frappe.tests import IntegrationTestCase

from upande_coffee.upande_coffee.doctype.outturn_statement.outturn_statement import _weight_problem


class TestOutturnWeights(IntegrationTestCase):
	def test_matches_received(self):
		self.assertIsNone(_weight_problem(2270, received=2270, milled=0))

	def test_within_half_a_kilo(self):
		self.assertIsNone(_weight_problem(2269.6, received=2270, milled=0))
		self.assertIsNone(_weight_problem(2270.4, received=2270, milled=0))

	def test_more_than_arrived(self):
		msg = _weight_problem(2400, received=2270, milled=0)
		self.assertIn("more than arrived", msg)

	def test_booked_weight_typed_instead_of_received(self):
		msg = _weight_problem(2040, received=2270, milled=0)
		self.assertIn("less than arrived", msg)
		self.assertIn("2270", msg)

	def test_rest_of_a_part_milled_booking(self):
		self.assertIsNone(_weight_problem(270, received=2270, milled=2000))
		self.assertIn("less than arrived", _weight_problem(200, received=2270, milled=2000))

	def test_nothing_received_yet_is_not_checked(self):
		self.assertIsNone(_weight_problem(2040, received=0, milled=0))
