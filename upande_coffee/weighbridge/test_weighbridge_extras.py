# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today

from upande_sensors.api import weighbridge as wb

from upande_coffee.weighbridge import extras
from upande_coffee.weighbridge.test_weighbridge_allocation import BLOCK, PREFIX, internal_customer, make_pickup


def _bridge(crops="Coffee"):
	return frappe._dict(name=PREFIX, crop_list=[c for c in crops.split(",") if c], trip_links=1)


def _set_trip_links(value):
	settings = frappe.get_doc("Sensor Settings")
	for r in settings.scales:
		if r.ticket_prefix == PREFIX:
			r.trip_links = value
	settings.save(ignore_permissions=True)
	frappe.clear_document_cache("Sensor Settings", "Sensor Settings")


def _external_customer():
	name = "WB Extras Outgrower"
	if not frappe.db.exists("Customer", name):
		frappe.get_doc({"doctype": "Customer", "customer_name": name, "customer_type": "Company"}).insert(
			ignore_mandatory=True)
	return name


class IntegrationTestWeighbridgeExtras(IntegrationTestCase):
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

	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_document_cache("Sensor Settings", "Sensor Settings")

	def _tractor_pickup(self, asset_name):
		hp = make_pickup(5)
		asset = frappe.get_all("Asset", pluck="name", limit=1)
		if not asset:
			self.skipTest("no Asset on this site")
		frappe.db.set_value("Asset", asset[0], "asset_name", asset_name)
		frappe.db.set_value("Harvest Pickup", hp.name, "tractor", asset[0])
		return hp

	def test_open_pickup_listed_with_vehicle_key(self):
		hp = self._tractor_pickup(" KTCB 485H")
		rec = next(r for r in extras.pull_extras(_bridge())["records"] if r["name"] == hp.name)
		self.assertEqual(rec["vehicle"], "KTCB 485H")
		self.assertEqual(rec["vehicle_key"], "KTCB485H")
		self.assertEqual(rec["count_label"], "debes")
		self.assertEqual(rec["count"], 5)
		self.assertEqual(rec["parts"], [{"label": BLOCK, "count": 5}])
		self.assertEqual(rec["lines"], [f"Blocks {BLOCK}"])

	def test_non_coffee_scale_gets_nothing(self):
		make_pickup(2)
		self.assertEqual(extras.pull_extras(_bridge("Flowers")), {})

	def test_weighed_pickup_not_listed(self):
		hp = make_pickup(2)
		frappe.db.set_value("Harvest Pickup", hp.name, "weighbridge_ticket", frappe.get_all("Weighbridge Ticket", pluck="name", limit=1)[0] if frappe.db.count("Weighbridge Ticket") else None)
		if not frappe.db.get_value("Harvest Pickup", hp.name, "weighbridge_ticket"):
			frappe.db.sql("update `tabHarvest Pickup` set weighbridge_ticket='X-TEST' where name=%s", hp.name)
		self.assertNotIn(hp.name, [r["name"] for r in extras.pull_extras(_bridge())["records"]])

	def test_old_pickup_not_listed(self):
		hp = make_pickup(2)
		frappe.db.set_value("Harvest Pickup", hp.name, "date", add_days(today(), -3))
		self.assertNotIn(hp.name, [r["name"] for r in extras.pull_extras(_bridge())["records"]])

	def test_bins_report_held_kg(self):
		settings = frappe.get_doc("Coffee Settings")
		wh = frappe.get_all("Warehouse", filters={"is_group": 0}, pluck="name", limit=1)[0]
		settings.set("post_harvest_bins", [])
		settings.append("post_harvest_bins", {"warehouse": wh, "parchment_type": "P1", "capacity_kg": 5000, "active": 0})
		settings.flags.ignore_validate = True
		settings.save(ignore_permissions=True)
		loc = next(l for l in extras.pull_extras(_bridge())["locations"] if l["name"] == wh)
		self.assertEqual((loc["label"], loc["kind"], loc["capacity_kg"], loc["active"]), (wh, "P1", 5000, 0))
		self.assertIsInstance(loc["held_kg"], float)

	def test_booking_listed_until_intake_exists(self):
		so = self._booking()
		bookings = extras.pull_extras(_bridge())["bookings"]
		row = next(b for b in bookings if b["name"] == so.name)
		self.assertEqual((row["party"], row["label"]), (so.customer, so.custom_outturn_number))
		frappe.db.sql("""insert into `tabCoffee Intake` (name, sales_order, docstatus, creation, modified, owner, modified_by)
			values ('COI-TEST-EXTRAS', %s, 1, now(), now(), 'Administrator', 'Administrator')""", so.name)
		self.assertNotIn(so.name, [b["name"] for b in extras.pull_extras(_bridge())["bookings"]])

	def _booking(self):
		taken = frappe.get_all("Coffee Intake", filters={"sales_order": ["is", "set"]}, pluck="sales_order")
		so = frappe.get_all("Sales Order", filters={"docstatus": 1, "name": ["not in", taken or [""]]}, limit=1, pluck="name")
		if not so:
			self.skipTest("no submitted Sales Order on this site")
		doc = frappe.get_doc("Sales Order", so[0])
		cust = _external_customer()
		frappe.db.set_value("Sales Order", doc.name, {"customer": cust, "custom_outturn_number": "WBX-1",
			"transaction_date": today()})
		return frappe.get_doc("Sales Order", doc.name)

	def test_pull_end_to_end_through_hook(self):
		hp = make_pickup(3)
		extra = wb.pull(PREFIX)["extras"]
		self.assertIn(hp.name, [r["name"] for r in extra["records"]])
		for key in ("locations", "bookings", "as_of"):
			self.assertIn(key, extra)
		_set_trip_links(0)
		self.assertEqual(wb.pull(PREFIX)["extras"], {})


class IntegrationTestEstateOrder(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.set_single_value("Coffee Settings", {
			"estate_customer": internal_customer(), "estate_order_item": "Coffee Grade AA"})

	def tearDown(self):
		frappe.db.rollback()

	def test_week_order_created_once_per_week(self):
		from upande_coffee.weighbridge.estate_order import week_order

		a = week_order("2026-12-09")
		self.assertEqual(week_order("2026-12-13"), a)  # same ISO week, Sunday
		b = week_order("2026-12-14")
		self.assertNotEqual(a, b)
		self.assertEqual(frappe.db.get_value("Sales Order", a, "custom_estate_week"), "2026-W50")
		self.assertEqual(frappe.db.get_value("Sales Order", b, "custom_estate_week"), "2026-W51")
		for n in (a, b):
			so = frappe.get_doc("Sales Order", n)
			self.assertEqual(so.docstatus, 1)
			self.assertTrue(so.custom_outturn_number)

	def test_week_order_needs_settings(self):
		from upande_coffee.weighbridge.estate_order import week_order

		frappe.db.set_single_value("Coffee Settings", "estate_customer", "")
		with self.assertRaises(frappe.ValidationError):
			week_order("2026-12-09")

	def test_week_key_year_end(self):
		from upande_coffee.weighbridge.estate_order import week_key

		self.assertEqual(week_key("2026-12-31"), "2026-W53")
		self.assertEqual(week_key("2027-01-01"), "2026-W53")
		self.assertEqual(week_key("2027-01-04"), "2027-W01")

	def test_estate_week_field_is_indexed(self):
		# The locking lookup in week_order must not scan the whole Sales Order table.
		self.assertEqual(frappe.db.get_value("Custom Field", "Sales Order-custom_estate_week", "search_index"), 1)
