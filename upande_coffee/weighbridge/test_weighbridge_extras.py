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


	# --- final fix wave
	def _held(self, wh):
		return next(l for l in extras.pull_extras(_bridge())["locations"] if l["name"] == wh)["held_kg"]

	def test_waiting_loads_count_in_bin_figure(self):
		# I4: kg weighed into or out of a bin but not yet in the books is part of the bin figure.
		from unittest.mock import patch

		from frappe.utils import add_to_date, now_datetime

		from upande_coffee.weighbridge.test_weighbridge_allocation import alloc, make_da
		from upande_coffee.weighbridge.test_weighbridge_auto import push, push_one, ticket_item

		b1, b6 = "BIN 1 - KL", "BIN 6 - KL"
		h1, h6 = self._held(b1), self._held(b6)
		with patch("upande_coffee.weighbridge.auto.auto_allocate"):  # keep them waiting for the office
			push_one("Tables → storage bins", 3500, 3000, {"location": b1})  # +500 into BIN 1
			push_one("Bins → dry mill", 9000, 8800, {"location": b1})  # -200 out of BIN 1
			push_one("Bin → bin", 3000, 2900, {"location": b6, "to_location": b1})  # BIN 6 -100, BIN 1 +100
		self.assertEqual((self._held(b1), self._held(b6)), (h1 + 400, h6 - 100))
		# allocated to a drying assignment that is still open: still not in the books, still counted
		da = make_da(["P1"])
		t = push_one("Tables → storage bins", 3300, 3000, {"location": b1})  # 300
		alloc(t, [{"coffee_type": "P1", "qty_kg": 300, "warehouse": b1}], drying_assignment=da.name).submit()
		self.assertEqual(self._held(b1), h1 + 700)
		# a ticket made after the list's as_of is the PC's own to add: not counted here too
		item = ticket_item("Tables → storage bins", 3100, 3000, {"location": b1})
		item["data"]["created_at"] = add_to_date(now_datetime(), hours=1).strftime("%Y-%m-%dT%H:%M:%S")
		push(item)
		self.assertEqual(self._held(b1), h1 + 700)

	def test_one_failing_list_does_not_empty_the_others(self):
		# I5: each list is guarded on its own, and the failure is logged in a way a GET keeps.
		from unittest.mock import patch

		make_pickup(2)
		calls = []
		with patch.object(extras, "_locations", side_effect=RuntimeError("bins boom")), \
				patch.object(frappe, "log_error", side_effect=lambda *a, **kw: calls.append(kw)):
			out = extras.pull_extras(_bridge())
		self.assertEqual(out["locations"], [])
		self.assertTrue(out["records"])
		self.assertIn("bookings", out)
		self.assertIn("as_of", out)
		self.assertEqual(len(calls), 1)
		self.assertTrue(calls[0].get("defer_insert"))

	def test_renamed_crop_still_gets_extras(self):
		# I8: coffee is recognised by the load types' coffee next steps, not by the crop's name.
		settings = frappe.get_doc("Sensor Settings")
		for table in ("crops", "load_types", "fields", "list_values"):
			for r in settings.get(table):
				if r.get("crop") == "Coffee":
					r.crop = "Arabica"
		for r in settings.scales:
			r.crops = (r.crops or "").replace("Coffee", "Arabica")
		settings.save(ignore_permissions=True)
		frappe.clear_document_cache("Sensor Settings", "Sensor Settings")
		hp = make_pickup(2)
		out = extras.pull_extras(_bridge("Arabica"))
		self.assertIn(hp.name, [r["name"] for r in out["records"]])
		self.assertEqual(extras.pull_extras(_bridge("Coffee")), {})  # no coffee load types under that crop now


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
