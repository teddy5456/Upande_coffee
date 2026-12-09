# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, now_datetime, today

from upande_sensors.api import weighbridge as wb

from upande_coffee.weighbridge.test_weighbridge_allocation import (
	BIN_TO_BIN,
	CHERRY,
	INTERNAL,
	P1,
	PREFIX,
	bin_qty,
	ensure_customer,
	internal_customer,
	make_pickup,
	receive_into_bin,
)
from upande_coffee.weighbridge.test_weighbridge_extras import _set_trip_links

OUTGROWER = "Outgrower parchment in"
TABLES = "Tables → storage bins"
_seq = {"n": 0}


def ticket_item(load_type, first, second, links, party_name="", bags=0):
	"""One PC outbox row: a two-weighing ticket carrying trip links."""
	_seq["n"] += 1
	no = f"{PREFIX}-A{frappe.generate_hash(length=4).upper()}{_seq['n']:02d}"
	return {"uid": f"{PREFIX}:ticket:{no}", "kind": "ticket", "data": {
		"ticket_no": no, "load_type": load_type, "direction": "Incoming" if first > second else "Outgoing",
		"party_type": "Customer" if party_name else "", "party_name": party_name,
		"vehicle": "KDA 123X", "driver": "D", "operator": "Jane", "bags": bags, "links": links,
		"first_kg": first, "first_time": None, "first_frame": wb.make_frame_hex(first), "first_manual": 0,
		"second_kg": second, "second_time": None, "second_frame": wb.make_frame_hex(second), "second_manual": 0,
		"net_kg": abs(first - second), "created_at": now_datetime().strftime("%Y-%m-%dT%H:%M:%S"), "simulated": 0}}


def push(*items):
	res = wb.push(PREFIX, list(items))
	for r in res["results"]:
		assert r["status"] in ("created", "exists"), res
	return [i["data"]["ticket_no"] for i in items]


def push_one(*args, **kw):
	return push(ticket_item(*args, **kw))[0]


def allocation_for(ticket):
	name = frappe.db.get_value("Coffee Weighbridge Allocation", {"ticket": ticket, "docstatus": ["<", 2]})
	return frappe.get_doc("Coffee Weighbridge Allocation", name) if name else None


def ticket(name):
	return frappe.db.get_value("Weighbridge Ticket", name, ["allocation_status", "allocation_flag", "allocation_name"],
		as_dict=True)


class IntegrationTestWeighbridgeAuto(IntegrationTestCase):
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

	def assert_auto(self, d):
		self.assertIsNotNone(d)
		self.assertEqual((d.docstatus, d.auto_allocated, d.owner), (1, 1, "Administrator"))
		self.assertEqual(ticket(d.ticket).allocation_status, "Allocated")

	def test_cherry_ticket_auto_allocated_to_pickups(self):
		a, b = make_pickup(10), make_pickup(30)
		t = push_one(CHERRY, 6000, 5000, {"records": [a.name, b.name]})  # net 1000
		self.assert_auto(allocation_for(t))
		a.reload()
		b.reload()
		self.assertEqual((a.workflow_state, a.total_weight_kg, a.weighbridge_ticket), ("Weighed", 250, t))
		self.assertEqual((b.workflow_state, b.total_weight_kg), ("Weighed", 750))

	def test_bins_to_dry_mill_auto_posts_on_week_order(self):
		from upande_coffee.weighbridge.estate_order import week_order

		receive_into_bin(P1, "BIN 1 - KL", 5000)
		before = bin_qty(P1, "BIN 1 - KL")
		t = push_one(INTERNAL, 9000, 4000, {"location": "BIN 1 - KL"})  # net 5000
		d = allocation_for(t)
		self.assert_auto(d)
		self.assertEqual(d.sales_order, week_order(today()))
		self.assertTrue(frappe.db.get_value("Sales Order", d.sales_order, "custom_estate_week"))
		intake = frappe.get_doc("Coffee Intake", d.coffee_intake)
		self.assertEqual(intake.docstatus, 1)
		self.assertEqual((intake.items[0].parchment_type, intake.items[0].source_warehouse), (P1, "BIN 1 - KL"))
		self.assertEqual(bin_qty(P1, "BIN 1 - KL"), before - 5000)

	def test_outgrower_booking_auto_posts_intake(self):
		cust = ensure_customer("WB Auto Outgrower")
		so = frappe.get_doc({"doctype": "Sales Order", "customer": cust, "company": "Kaitet Ltd.",
			"transaction_date": today(), "delivery_date": today(),
			"items": [{"item_code": "Coffee Grade AA", "qty": 1, "rate": 1,
				"warehouse": frappe.db.get_single_value("Coffee Settings", "milled_store_warehouse")}]})
		so.flags.ignore_mandatory = True
		so.custom_outturn_number = f"WBA{frappe.generate_hash(length=5)}"
		so.insert()
		so.submit()
		t = push_one(OUTGROWER, 4000, 3000, {"booking": so.name}, party_name=cust)  # net 1000
		d = allocation_for(t)
		self.assert_auto(d)
		self.assertEqual(d.sales_order, so.name)
		intake = frappe.get_doc("Coffee Intake", d.coffee_intake)
		self.assertEqual(intake.docstatus, 1)
		self.assertEqual(intake.items[0].parchment_type, frappe.db.get_single_value("Coffee Settings", "parchment_item"))
		self.assertEqual(flt(intake.items[0].qty_kg), 1000)

	def test_bin_to_bin_auto_transfers(self):
		receive_into_bin(P1, "BIN 6 - KL", 1000)
		src, dst = bin_qty(P1, "BIN 6 - KL"), bin_qty(P1, "BIN 1 - KL")
		t = push_one(BIN_TO_BIN, 3000, 2200, {"location": "BIN 6 - KL", "to_location": "BIN 1 - KL"})  # net 800
		d = allocation_for(t)
		self.assert_auto(d)
		self.assertEqual(frappe.db.get_value("Stock Entry", d.stock_entry, "docstatus"), 1)
		self.assertEqual((bin_qty(P1, "BIN 6 - KL"), bin_qty(P1, "BIN 1 - KL")), (src - 800, dst + 800))

	def test_tables_to_bins_left_for_office(self):
		t = push_one(TABLES, 3200, 2500, {"location": "BIN 1 - KL"})
		self.assertIsNone(allocation_for(t))
		self.assertEqual((ticket(t).allocation_status, ticket(t).allocation_flag), ("To Allocate", None))

	# --- review focus
	def test_resent_ticket_not_allocated_twice(self):
		a = make_pickup(10)
		item = ticket_item(CHERRY, 6000, 5000, {"records": [a.name]})
		t = push(item)[0]
		res = wb.push(PREFIX, [item])  # lost reply: the PC sends it again
		self.assertEqual(res["results"][0]["status"], "exists")
		self.assertEqual(frappe.db.count("Coffee Weighbridge Allocation", {"ticket": t}), 1)
		self.assertIsNone(ticket(t).allocation_flag)
		# called again by hand (a second hook run): skipped, no flag
		from upande_coffee.weighbridge.auto import auto_allocate

		auto_allocate(ticket_name=t)
		self.assertEqual(frappe.db.count("Coffee Weighbridge Allocation", {"ticket": t}), 1)
		self.assertIsNone(ticket(t).allocation_flag)

	def test_failure_rolls_back_and_flags(self):
		from upande_coffee.weighbridge.estate_order import week_key

		held = bin_qty(P1, "BIN 1 - KL")
		net = max(flt(held, 0), 0) + 5000  # more than the bin holds: the intake cannot post
		key = week_key(today())
		orders = frappe.db.count("Sales Order", {"custom_estate_week": key})
		errors = frappe.db.count("Error Log")
		t = push_one(INTERNAL, net + 4000, 4000, {"location": "BIN 1 - KL"})
		tk = ticket(t)
		self.assertEqual(tk.allocation_status, "To Allocate")
		self.assertTrue((tk.allocation_flag or "").startswith("To check: "), tk.allocation_flag)
		self.assertLessEqual(len(tk.allocation_flag), 140)
		self.assertIsNone(allocation_for(t))
		self.assertFalse(frappe.db.exists("Coffee Intake", {"weighbridge_ticket": t}))
		self.assertEqual(frappe.db.count("Sales Order", {"custom_estate_week": key}), orders)  # week order rolled back too
		self.assertTrue(frappe.db.exists("Weighbridge Event", {"ticket": t, "action": "AUTO_FAILED"}))
		self.assertGreater(frappe.db.count("Error Log"), errors)
		self.assertEqual(bin_qty(P1, "BIN 1 - KL"), held)

	def test_pickup_already_weighed_goes_to_check(self):
		a = make_pickup(10)
		t1 = push_one(CHERRY, 6000, 5000, {"records": [a.name]})
		self.assert_auto(allocation_for(t1))
		t2 = push_one(CHERRY, 5500, 5000, {"records": [a.name]})
		self.assertIsNone(allocation_for(t2))
		tk = ticket(t2)
		self.assertEqual(tk.allocation_status, "To Allocate")
		self.assertTrue(tk.allocation_flag.startswith("To check: "))
		a.reload()
		self.assertEqual((a.weighbridge_ticket, a.total_weight_kg), (t1, 1000))

	def test_two_tickets_same_push_share_week_order(self):
		from upande_coffee.weighbridge.estate_order import week_key

		receive_into_bin(P1, "BIN 1 - KL", 10000)
		t1, t2 = push(ticket_item(INTERNAL, 9000, 4000, {"location": "BIN 1 - KL"}),
			ticket_item(INTERNAL, 7000, 4000, {"location": "BIN 1 - KL"}))
		d1, d2 = allocation_for(t1), allocation_for(t2)
		self.assert_auto(d1)
		self.assert_auto(d2)
		self.assertEqual(d1.sales_order, d2.sales_order)
		self.assertEqual(frappe.db.count("Sales Order", {"custom_estate_week": week_key(today()), "docstatus": 1}), 1)

	# --- final fix wave
	def test_links_without_the_handlers_key_are_flagged(self):
		# I7c: the PC sent links, but not the one this load type needs: say so, do not skip silently.
		t = push_one(CHERRY, 6000, 5000, {"location": "BIN 1 - KL"})
		tk = ticket(t)
		self.assertIsNone(allocation_for(t))
		self.assertEqual((tk.allocation_status, tk.allocation_flag), ("To Allocate", "To check: links name no records"))
		t2 = push_one(BIN_TO_BIN, 3000, 2200, {"location": "BIN 6 - KL"})
		self.assertEqual(ticket(t2).allocation_flag, "To check: links name no location and to_location")

	def test_flag_skipped_when_ticket_already_allocated(self):
		# I7b: a lost race (another allocator took the ticket) must not flag an allocated ticket.
		from upande_coffee.weighbridge import auto

		t = push_one(TABLES, 3200, 2500, {"location": "BIN 1 - KL"})  # left for the office
		frappe.db.set_value("Weighbridge Ticket", t, "allocation_status", "Allocated")
		try:
			raise frappe.ValidationError("lost the race")
		except Exception as e:
			auto._flag(frappe.get_doc("Weighbridge Ticket", t), e)
		self.assertIsNone(ticket(t).allocation_flag)
		frappe.db.set_value("Weighbridge Ticket", t, "allocation_status", "To Allocate")
		try:
			raise frappe.ValidationError("bin too small")
		except Exception as e:
			auto._flag(frappe.get_doc("Weighbridge Ticket", t), e)
		self.assertEqual(ticket(t).allocation_flag, "To check: bin too small")

	def test_flag_cleared_when_office_allocates(self):
		# I7a end to end: a flagged auto failure, then the office allocates by hand.
		from upande_coffee.weighbridge.test_weighbridge_allocation import alloc

		a = make_pickup(10)
		push_one(CHERRY, 6000, 5000, {"records": [a.name]})
		t2 = push_one(CHERRY, 5500, 5000, {"records": [a.name]})  # a is already weighed: flagged
		self.assertTrue(ticket(t2).allocation_flag.startswith("To check: "))
		c = make_pickup(5)
		alloc(t2, [{"harvest_pickup": c.name, "pickup_row": c.block_pickups[0].name, "qty_kg": 500}]).submit()
		self.assertEqual((ticket(t2).allocation_status, ticket(t2).allocation_flag), ("Allocated", None))
