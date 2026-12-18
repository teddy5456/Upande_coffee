import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, nowdate

from upande_coffee.api.dispatchapi import _set_posting


class TestDispatchPosting(IntegrationTestCase):
	"""A dispatch note made on the page is posted when the truck leaves, not when it was drafted:
	coffee milled after the draft must count (MAT-DN-2026-01399, 17 Dec)."""

	def dn(self, **kw):
		return frappe.get_doc(dict(doctype="Delivery Note", **kw))

	def test_today_is_stamped_at_save_and_submit(self):
		d = self.dn(set_posting_time=1, posting_date=nowdate(), posting_time="06:00:00")
		_set_posting(d, nowdate())
		self.assertEqual(d.set_posting_time, 0)
		self.assertEqual(getdate(d.posting_date), getdate(nowdate()))

	def test_blank_date_means_today(self):
		d = self.dn()
		_set_posting(d, None)
		self.assertEqual(d.set_posting_time, 0)
		self.assertEqual(getdate(d.posting_date), getdate(nowdate()))

	def test_past_date_is_end_of_that_day(self):
		y = add_days(nowdate(), -1)
		d = self.dn(posting_time="16:47:05")
		_set_posting(d, y)
		self.assertEqual(d.set_posting_time, 1)
		self.assertEqual(getdate(d.posting_date), getdate(y))
		self.assertEqual(str(d.posting_time), "23:59:59")

	def test_future_date_left_for_erpnext_to_refuse(self):
		t = add_days(nowdate(), 1)
		d = self.dn()
		_set_posting(d, t)
		self.assertEqual(d.set_posting_time, 1)
		self.assertEqual(getdate(d.posting_date), getdate(t))
