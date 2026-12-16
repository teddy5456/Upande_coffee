# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt


import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime, today

from upande_sensors.api import weighbridge as wb

from upande_coffee.post_harvest import takeoff

PREFIX = "TCW"
BLOCK = "BLOCK BLK 1 - KL"
CHERRY = "Cherry → wet mill"
INTERNAL = "Bins → dry mill"
DISPATCH = "Clean coffee out"
P1 = "Coffee Parchment-P1"

_seq = {"n": 0}


def push_ticket(load_type, first, second, party_name=""):
	_seq["n"] += 1
	no = f"{PREFIX}-{frappe.generate_hash(length=4).upper()}{_seq['n']:02d}"
	direction = "Incoming" if first > second else "Outgoing"
	res = wb.push(PREFIX, [{"uid": f"{PREFIX}:ticket:{no}", "kind": "ticket", "data": {
		"ticket_no": no, "load_type": load_type, "direction": direction,
		"party_type": "Customer" if party_name else "", "party_name": party_name,
		"vehicle": "KDA 123X", "driver": "D", "operator": "Jane",
		"first_kg": first, "first_time": None, "first_frame": wb.make_frame_hex(first), "first_manual": 0,
		"second_kg": second, "second_time": None, "second_frame": wb.make_frame_hex(second), "second_manual": 0,
		"net_kg": abs(first - second), "created_at": now_datetime().strftime("%Y-%m-%dT%H:%M:%S"), "simulated": 0}}])
	assert res["results"][0]["status"] == "created", res
	return no


def make_pickup(buckets):
	if not frappe.db.exists("Harvester", "WB-TEST-PICKER"):
		frappe.get_doc({"doctype": "Harvester", "harvester_id": "WB-TEST-PICKER",
			"full_name": "WB Test Picker"}).insert(ignore_mandatory=True)
	for _ in range(buckets):
		frappe.get_doc({"doctype": "Harvest Log", "harvester_id": "WB-TEST-PICKER", "block": BLOCK,
			"date": today()}).insert()
	return frappe.get_doc({"doctype": "Harvest Pickup", "date": today(),
		"block_pickups": [{"block": BLOCK, "bucket_count": buckets}]}).insert()


def alloc(ticket, rows, **kw):
	doc = frappe.get_doc({"doctype": "Coffee Weighbridge Allocation", "ticket": ticket, "rows": rows, **kw})
	doc.insert()
	return doc


def ensure_customer(name, internal=0):
	if not frappe.db.exists("Customer", name):
		doc = {"doctype": "Customer", "customer_name": name, "customer_type": "Company"}
		if internal:
			doc.update(is_internal_customer=1, represents_company="Kaitet Ltd.", companies=[{"company": "Kaitet Ltd."}])
		frappe.get_doc(doc).insert(ignore_mandatory=True)
	return name


def internal_customer():
	"""The site's internal customer for Kaitet Ltd. (one per company), else a new one."""
	name = frappe.db.get_value("Customer", {"is_internal_customer": 1, "represents_company": "Kaitet Ltd."})
	return name or ensure_customer("WB Test Estate", internal=1)


class IntegrationTestWeighbridgeAllocation(IntegrationTestCase):
	def setUp(self):
		# Each test rolls back in tearDown, so fixtures are (re)made per test.
		from upande_coffee.weighbridge.setup import ensure_load_types

		frappe.set_user("Administrator")
		ensure_load_types()
		settings = frappe.get_doc("Sensor Settings")
		if not any(r.ticket_prefix == PREFIX for r in settings.scales):
			settings.append("scales", {"ticket_prefix": PREFIX, "title": "Coffee Test Bridge", "crops": "Coffee",
				"active": 1, "device_user": "Administrator"})
			settings.save(ignore_permissions=True)

	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_cache(doctype="Harvest Pickup")  # a test may add Custom DocPerm rows, rolled back above
		frappe.clear_document_cache("Sensor Settings", "Sensor Settings")

	def cherry_pair(self):
		a, b = make_pickup(10), make_pickup(30)
		t = push_ticket(CHERRY, 6000, 5000)  # net 1000
		return t, a, b

	def cherry_rows(self, a, b, qa=250, qb=750):
		return [{"harvest_pickup": a.name, "pickup_row": a.block_pickups[0].name, "qty_kg": qa},
			{"harvest_pickup": b.name, "pickup_row": b.block_pickups[0].name, "qty_kg": qb}]

	def test_split_proposal_by_bucket_share(self):
		from upande_coffee.weighbridge.handlers import propose_cherry_split

		t, a, b = self.cherry_pair()
		rows = propose_cherry_split(t, [a.name, b.name])
		self.assertEqual([r["qty_kg"] for r in rows], [250, 750])
		self.assertEqual([r["buckets"] for r in rows], [10, 30])

	def test_load_type_handler_comes_from_ticket(self):
		t, a, b = self.cherry_pair()
		d = alloc(t, self.cherry_rows(a, b))
		self.assertEqual((d.handler, d.net_kg, d.allocated_kg, d.difference_kg), ("Coffee Cherry Intake", 1000, 1000, 0))

	def test_cherry_submit_weighs_pickups(self):
		t, a, b = self.cherry_pair()
		d = alloc(t, self.cherry_rows(a, b))
		d.submit()
		a.reload()
		b.reload()
		self.assertEqual((a.workflow_state, a.total_weight_kg, a.weighbridge_ticket), ("Weighed", 250, t))
		self.assertEqual((b.workflow_state, b.total_weight_kg), ("Weighed", 750))
		tk = frappe.get_doc("Weighbridge Ticket", t)
		self.assertEqual((tk.allocation_status, tk.allocated_kg, tk.allocation_name), ("Allocated", 1000, d.name))

	def test_receive_uses_ticket_weight_without_bucket_scaling(self):
		from upande_coffee.api.pickupapi import receive_pickup

		t, a, b = self.cherry_pair()
		alloc(t, self.cherry_rows(a, b)).submit()
		res = receive_pickup(a.name, 8)  # 2 of 10 buckets "missing" — the bridge weighed what arrived
		self.assertEqual(res["received_weight_kg"], 250)
		self.assertEqual(frappe.db.get_value("Stock Entry Detail", {"parent": res["stock_entry"]}, "qty"), 250)

	def test_cherry_cancel_returns_pickups_to_draft(self):
		t, a, b = self.cherry_pair()
		d = alloc(t, self.cherry_rows(a, b))
		d.submit()
		d.cancel()
		a.reload()
		self.assertEqual((a.workflow_state, a.total_weight_kg, a.weighbridge_ticket), ("Draft", 0, None))
		self.assertEqual(frappe.db.get_value("Weighbridge Ticket", t, "allocation_status"), "To Allocate")

	def test_tolerance_breach_refused(self):
		t, a, b = self.cherry_pair()
		with self.assertRaises(frappe.ValidationError):
			alloc(t, self.cherry_rows(a, b, 250, 740))  # 990 of 1000, tolerance 5 kg

	def test_second_allocation_for_ticket_refused(self):
		t, a, b = self.cherry_pair()
		alloc(t, self.cherry_rows(a, b))
		c, e = make_pickup(10), make_pickup(30)
		with self.assertRaises(frappe.ValidationError):
			alloc(t, self.cherry_rows(c, e))

	def test_internal_intake_creates_draft_coffee_intake(self):
		cust = internal_customer()
		so = frappe.get_doc({"doctype": "Sales Order", "customer": cust, "company": "Kaitet Ltd.",
			"transaction_date": today(), "delivery_date": today(),
			"items": [{"item_code": "Coffee Grade AA", "qty": 1, "rate": 1,
				"warehouse": frappe.db.get_single_value("Coffee Settings", "milled_store_warehouse")}]})
		so.flags.ignore_mandatory = True
		so.custom_outturn_number = f"WBT{frappe.generate_hash(length=5)}"
		so.insert()
		t = push_ticket(INTERNAL, 9000, 4000)  # net 5000
		d = alloc(t, [{"parchment_type": P1, "qty_kg": 5000, "warehouse": "BIN 1 - KL"}], sales_order=so.name)
		d.submit()
		intake = frappe.get_doc("Coffee Intake", d.coffee_intake)
		self.assertEqual((intake.docstatus, intake.is_internal, intake.sales_order), (0, 1, so.name))
		self.assertEqual((intake.items[0].parchment_type, intake.items[0].qty_kg, intake.items[0].source_warehouse),
			(P1, 5000, "BIN 1 - KL"))
		self.assertEqual(intake.weighbridge_ticket, t)
		d.cancel()
		self.assertFalse(frappe.db.exists("Coffee Intake", intake.name))

	def test_dispatch_over_tolerance_needs_reason(self):
		cust = ensure_customer("WB Test Buyer")
		dn = frappe.get_doc({"doctype": "Delivery Note", "customer": cust, "company": "Kaitet Ltd.",
			"posting_date": today(), "set_warehouse": frappe.db.get_single_value("Coffee Settings", "milled_store_warehouse"),
			"items": [{"item_code": "Coffee Grade AA", "qty": 600, "rate": 1}]})
		dn.flags.ignore_mandatory = True
		dn.insert()
		t = push_ticket(DISPATCH, 5000, 5640, party_name=cust)  # net 640 vs DN 600 = 6.7 %
		with self.assertRaises(frappe.ValidationError):
			alloc(t, [], delivery_note=dn.name)
		d = alloc(t, [], delivery_note=dn.name, difference_reason="Pallets on the truck")
		self.assertEqual((d.allocated_kg, d.difference_kg), (600, 40))
		d.submit()
		self.assertEqual(frappe.db.get_value("Delivery Note", dn.name, "weighbridge_ticket"), t)
		self.assertEqual(frappe.db.get_value("Weighbridge Ticket", t, "allocation_status"), "Allocated")

	def test_dispatch_truck_takes_one_ticket(self):
		cust = ensure_customer("WB Test Buyer")
		dn = frappe.get_doc({"doctype": "Delivery Note", "customer": cust, "company": "Kaitet Ltd.",
			"posting_date": today(), "set_warehouse": frappe.db.get_single_value("Coffee Settings", "milled_store_warehouse"),
			"items": [{"item_code": "Coffee Grade AA", "qty": 600, "rate": 1}]})
		dn.flags.ignore_mandatory = True
		dn.insert()
		first = push_ticket(DISPATCH, 5000, 5600, party_name=cust)
		alloc(first, [], delivery_note=dn.name).submit()
		second = push_ticket(DISPATCH, 5000, 5600, party_name=cust)
		with self.assertRaises(frappe.ValidationError) as e:
			alloc(second, [], delivery_note=dn.name, difference_reason="a second weighing")
		self.assertIn(first, str(e.exception))
		self.assertEqual(frappe.db.get_value("Delivery Note", dn.name, "weighbridge_ticket"), first)
		self.assertEqual(frappe.db.get_value("Weighbridge Ticket", second, "allocation_status"), "To Allocate")

	def test_dashboard_queue_and_totals(self):
		from upande_coffee.weighbridge.dashboard import get_dashboard

		t = push_ticket(CHERRY, 6000, 5000)
		data = get_dashboard()
		self.assertIn(t, [q["ticket_no"] for q in data["queue"]])
		cherry = next(r for r in data["by_load_type"] if r["load_type"] == CHERRY)
		self.assertGreaterEqual(cherry["today_kg"], 1000)
		self.assertIn("stages", data)
		self.assertIn("bridges", data)

	def test_receiver_without_pickup_write_can_allocate_cherry(self):
		# The coffee office allocates with Coffee Receiver alone; that role has no
		# Harvest Pickup write on Kaitet, so the pickup moves ride on the allocation.
		user = "wb-test-receiver@upande.local"
		if not frappe.db.exists("User", user):
			frappe.get_doc({"doctype": "User", "email": user, "first_name": "WB Receiver", "send_welcome_email": 0,
				"roles": [{"role": "Coffee Receiver"}]}).insert(ignore_permissions=True)
		self.assertFalse(frappe.has_permission("Harvest Pickup", "write", user=user))
		from upande_coffee.weighbridge.setup import ensure_permissions

		ensure_permissions()
		self.assertFalse(frappe.has_permission("Harvest Pickup", "write", user=user))
		t, a, b = self.cherry_pair()
		frappe.set_user(user)
		try:
			d = alloc(t, self.cherry_rows(a, b))
			d.submit()
		finally:
			frappe.set_user("Administrator")
		a.reload()
		self.assertEqual((a.workflow_state, a.total_weight_kg, a.weighbridge_ticket), ("Weighed", 250, t))
		self.assertTrue(frappe.has_permission("Harvest Pickup", "read", user=user))

	def test_drying_removal_refuses_type_not_on_tables(self):
		# The DA refuses to submit a removal of a type that never went on its tables,
		# so the allocation must refuse it up front rather than strand the DA.
		batch = frappe.db.get_value("Batch", {"item": frappe.db.get_single_value("Coffee Settings", "cherry_item")})
		table = frappe.get_all("Drying Table", pluck="name", limit=1)[0]
		da = frappe.get_doc({"doctype": "Drying Assignment", "batch": batch, "start_date": today(),
			"drying_status": "In Progress",
			"table_assignments": [{"drying_table": table, "coffee_type": "P1", "debes_quantity": 1, "initial_weight_kg": 50}]})
		da.flags.ignore_validate = True  # table capacity is not what this test is about
		da.insert()
		t = push_ticket("Tables → storage bins", 3200, 2500)  # net 700
		with self.assertRaisesRegex(frappe.ValidationError, "no P2 was put"):
			alloc(t, [{"coffee_type": "P1", "qty_kg": 560, "warehouse": "BIN 4 - KL"},
				{"coffee_type": "P2", "qty_kg": 140, "warehouse": "BIN 5 - KL"}], drying_assignment=da.name)
		d = alloc(t, [{"coffee_type": "P1", "qty_kg": 700, "warehouse": "BIN 4 - KL"}], drying_assignment=da.name)
		self.assertEqual(d.allocated_kg, 700)

	# --- final review fixes
	def test_submit_locks_the_ticket_row(self):
		# Two allocators submitting at once must serialise on the ticket row.
		from unittest.mock import patch

		t, a, b = self.cherry_pair()
		d = alloc(t, self.cherry_rows(a, b))
		real = frappe.db.get_value
		calls = []

		def spy(*args, **kw):
			calls.append((args[0] if args else kw.get("doctype"), kw.get("for_update")))
			return real(*args, **kw)

		with patch.object(frappe.db, "get_value", side_effect=spy):
			d.submit()
		self.assertIn(("Weighbridge Ticket", True), calls)

	def test_pickup_buttons_refused_outside_allocation(self):
		from frappe.model.workflow import apply_workflow

		t, a, b = self.cherry_pair()
		alloc(t, self.cherry_rows(a, b)).submit()
		with self.assertRaisesRegex(frappe.ValidationError, "allocation"):
			apply_workflow(frappe.get_doc("Harvest Pickup", a.name), "Unweigh")
		c = make_pickup(5)
		frappe.db.set_value("Harvest Pickup", c.name, "weighbridge_ticket", t)
		frappe.db.set_value("Harvest Pickup Detail", c.block_pickups[0].name, "weight_kg", 100)
		with self.assertRaisesRegex(frappe.ValidationError, "allocation"):
			apply_workflow(frappe.get_doc("Harvest Pickup", c.name), "Weigh by Ticket")

	def test_ensure_permissions_does_not_freeze_harvest_pickup(self):
		from upande_coffee.weighbridge.setup import ensure_permissions

		frappe.db.delete("Custom DocPerm", {"parent": "Harvest Pickup"})
		frappe.clear_cache(doctype="Harvest Pickup")
		ensure_permissions()
		self.assertFalse(frappe.db.exists("Custom DocPerm", {"parent": "Harvest Pickup"}))
		perms = frappe.get_meta("Harvest Pickup").permissions
		self.assertTrue(any(p.role == "Coffee Receiver" and p.read for p in perms))

	def test_allocation_helpers_need_a_coffee_role(self):
		from upande_coffee.weighbridge.handlers import candidate_pickups, propose_cherry_split

		t = push_ticket(CHERRY, 6000, 5000)
		user = "wb-test-nobody@upande.local"
		if not frappe.db.exists("User", user):
			frappe.get_doc({"doctype": "User", "email": user, "first_name": "Nobody", "send_welcome_email": 0,
				"roles": [{"role": "Weighbridge Device"}]}).insert(ignore_permissions=True)
		frappe.set_user(user)
		try:
			with self.assertRaises(frappe.PermissionError):
				candidate_pickups(t)
			with self.assertRaises(frappe.PermissionError):
				propose_cherry_split(t, [])
		finally:
			frappe.set_user("Administrator")

	def test_load_types_recoloured_in_upande_palette_unless_edited(self):
		from upande_coffee.weighbridge.setup import COLOURS, LOAD_TYPES, ensure_load_types

		def colour(name):
			return next(r.color for r in frappe.get_doc("Sensor Settings").load_types if r.load_type == name)

		settings = frappe.get_doc("Sensor Settings")
		for r in settings.load_types:
			if r.load_type == "Clean coffee out":
				r.color = "#0B2545"  # old seed colour
			if r.load_type == "Cherry → wet mill":
				r.color = "#123456"  # edited by hand
		settings.save(ignore_permissions=True)
		ensure_load_types()
		self.assertEqual(colour("Clean coffee out"), "#1c1b19")
		self.assertEqual(colour("Cherry → wet mill"), "#123456")
		self.assertEqual(dict(zip([lt[0] for lt in LOAD_TYPES], COLOURS))["Outgrower parchment in"], "#228883")

	def test_coffee_crop_and_load_types_seeded_into_settings(self):
		from upande_coffee.weighbridge.setup import LOAD_TYPES

		settings = frappe.get_doc("Sensor Settings")
		self.assertTrue(any(r.crop == "Coffee" for r in settings.crops))
		coffee = {r.load_type: r for r in settings.load_types if r.crop == "Coffee"}
		for name, _direction, _party, handler, *_ in LOAD_TYPES:
			self.assertEqual(coffee[name].allocation_handler, handler)

	def test_dashboard_lists_scales_from_settings(self):
		from upande_coffee.weighbridge.dashboard import get_dashboard

		self.assertIn(PREFIX, [b["name"] for b in get_dashboard()["bridges"]])

	def test_renamed_coffee_crop_is_not_seeded_again(self):
		from upande_coffee.weighbridge.setup import ensure_load_types

		settings = frappe.get_doc("Sensor Settings")
		for table in ("crops", "load_types", "fields", "list_values"):
			for r in settings.get(table):
				if r.get("crop") == "Coffee":
					r.crop = "Arabica"
		for r in settings.scales:
			r.crops = r.crops.replace("Coffee", "Arabica")
		settings.save(ignore_permissions=True)
		ensure_load_types()
		self.assertFalse(any(r.crop == "Coffee" for r in frappe.get_doc("Sensor Settings").crops))

	def test_link_kinds_seeded(self):
		from upande_coffee.weighbridge.setup import ensure_load_types

		ensure_load_types()
		rows = {r.load_type: r for r in frappe.get_doc("Sensor Settings").load_types}
		want = {"Cherry → wet mill": ("pickup", "Pickup"), "Cherry → drying tables": ("pickup", "Pickup"),
			"Tables → storage bins": ("bin", "Bin"), "Bins → dry mill": ("bin", "Bin"),
			"Outgrower parchment in": ("booking", "Outgrower booking"),
			"Clean coffee out": ("", "")}
		for name, (kind, label) in want.items():
			self.assertIn(name, rows)
			self.assertEqual((rows[name].link_kind or ""), kind, name)
			self.assertEqual((rows[name].link_label or ""), label, name)

	def test_link_flow_seeded_and_kept(self):
		from upande_coffee.weighbridge.setup import ensure_load_types

		settings = frappe.get_doc("Sensor Settings")
		for r in settings.load_types:
			if r.load_type == "Bins → dry mill":
				r.link_flow = ""
		settings.save(ignore_permissions=True)
		frappe.db.set_single_value("Coffee Settings", "load_types_seeded", 0)  # as on the first migrate
		ensure_load_types()
		rows = {r.load_type: r for r in frappe.get_doc("Sensor Settings").load_types}
		self.assertEqual(rows["Bins → dry mill"].link_flow, "Out")
		self.assertFalse(rows["Tables → storage bins"].link_flow)
		settings = frappe.get_doc("Sensor Settings")
		for r in settings.load_types:
			if r.load_type == "Bins → dry mill":
				r.link_flow = "In"
		settings.save(ignore_permissions=True)
		ensure_load_types()
		rows = {r.load_type: r for r in frappe.get_doc("Sensor Settings").load_types}
		self.assertEqual(rows["Bins → dry mill"].link_flow, "In")

	def test_blanked_link_values_stay_blank_after_migrate(self):
		# I6: link kind / label / flow are filled once; a value the site blanks later stays blank.
		from upande_coffee.weighbridge.setup import ensure_load_types

		ensure_load_types()
		self.assertEqual(frappe.db.get_single_value("Coffee Settings", "load_types_seeded", cache=False), 1)
		settings = frappe.get_doc("Sensor Settings")
		for r in settings.load_types:
			if r.load_type == INTERNAL:
				r.link_kind, r.link_label, r.link_flow = "", "", ""
		settings.save(ignore_permissions=True)
		ensure_load_types()
		row = next(r for r in frappe.get_doc("Sensor Settings").load_types if r.load_type == INTERNAL)
		self.assertEqual((row.link_kind or "", row.link_label or "", row.link_flow or ""), ("", "", ""))

	def test_seeded_site_marked_without_changes(self):
		# A site that already has the values (bench; live after its first migrate) only gets the marker.
		from upande_coffee.weighbridge.setup import ensure_load_types

		ensure_load_types()
		before = [(r.load_type, r.link_kind, r.link_label, r.link_flow, r.color)
			for r in frappe.get_doc("Sensor Settings").load_types]
		frappe.db.set_single_value("Coffee Settings", "load_types_seeded", 0)
		ensure_load_types()
		after = [(r.load_type, r.link_kind, r.link_label, r.link_flow, r.color)
			for r in frappe.get_doc("Sensor Settings").load_types]
		self.assertEqual(after, before)
		self.assertEqual(frappe.db.get_single_value("Coffee Settings", "load_types_seeded", cache=False), 1)

	def test_deleted_coffee_load_types_not_seeded_again(self):
		# T2: a site that deletes every coffee load type after the first seed does not get them back.
		from upande_coffee.weighbridge.setup import ensure_load_types

		ensure_load_types()
		settings = frappe.get_doc("Sensor Settings")
		settings.load_types = [r for r in settings.load_types if not (r.allocation_handler or "").startswith("Coffee ")]
		settings.save(ignore_permissions=True)
		ensure_load_types()
		self.assertFalse([r for r in frappe.get_doc("Sensor Settings").load_types
			if (r.allocation_handler or "").startswith("Coffee ")])

	def test_auto_allocated_cannot_be_set_from_outside(self):
		# M10: only the auto path may mark an allocation auto (it posts the intake at once).
		so = self.estate_order()
		t = push_ticket(INTERNAL, 9000, 4000)
		d = alloc(t, [{"parchment_type": P1, "qty_kg": 5000, "warehouse": "BIN 1 - KL"}],
			sales_order=so.name, auto_allocated=1)
		self.assertEqual(d.auto_allocated, 0)
		d.auto_allocated = 1
		d.save()
		self.assertEqual(frappe.db.get_value(d.doctype, d.name, "auto_allocated"), 0)
		d.reload()
		d.submit()
		self.assertEqual(frappe.db.get_value("Coffee Intake", d.coffee_intake, "docstatus"), 0)

	def test_office_allocation_clears_to_check_flag(self):
		# I7a: the office allocating a flagged ticket by hand clears the "To check:" note; other flags stay.
		t, a, b = self.cherry_pair()
		frappe.db.set_value("Weighbridge Ticket", t, "allocation_flag", "To check: pickup already weighed")
		alloc(t, self.cherry_rows(a, b)).submit()
		self.assertIsNone(frappe.db.get_value("Weighbridge Ticket", t, "allocation_flag"))
		t2, c, e = self.cherry_pair()
		frappe.db.set_value("Weighbridge Ticket", t2, "allocation_flag", "Checked by supervisor")
		alloc(t2, self.cherry_rows(c, e)).submit()
		self.assertEqual(frappe.db.get_value("Weighbridge Ticket", t2, "allocation_flag"), "Checked by supervisor")

	def test_site_link_kind_kept(self):
		from upande_coffee.weighbridge.setup import ensure_load_types

		settings = frappe.get_doc("Sensor Settings")
		for r in settings.load_types:
			if r.load_type == INTERNAL:
				r.link_kind = "pickup"
		settings.save(ignore_permissions=True)
		ensure_load_types()
		rows = {r.load_type: r for r in frappe.get_doc("Sensor Settings").load_types}
		self.assertEqual(rows[INTERNAL].link_kind, "pickup")

	def test_new_switches_round_trip_through_coffee_settings(self):
		from upande_coffee.weighbridge import settings_door

		logo = "/files/test-bridge-logo.png"
		coffee = frappe.get_doc("Coffee Settings")
		settings_door.load(coffee)
		coffee.weighbridge_loaded = 1
		for r in coffee.load_types:
			if r.load_type == INTERNAL:
				r.link_kind, r.link_label = "bin", "Bin"
		for r in coffee.scales:
			if r.ticket_prefix == PREFIX:
				r.trip_links, r.print_logo = 1, logo
		settings_door.save(coffee)
		sensor = frappe.get_doc("Sensor Settings")
		lt = next(r for r in sensor.load_types if r.load_type == INTERNAL)
		sc = next(r for r in sensor.scales if r.ticket_prefix == PREFIX)
		self.assertEqual((lt.link_kind, lt.link_label), ("bin", "Bin"))
		self.assertEqual((sc.trip_links, sc.print_logo), (1, logo))
		# and the other way: set on Sensor Settings, shown after load()
		lt.link_kind, lt.link_label, sc.trip_links, sc.print_logo = "pickup", "Pickup", 0, ""
		sensor.save(ignore_permissions=True)
		coffee2 = frappe.get_doc("Coffee Settings")
		settings_door.load(coffee2)
		self.assertEqual(next(r for r in coffee2.load_types if r.load_type == INTERNAL).link_kind, "pickup")
		self.assertEqual(next(r for r in coffee2.scales if r.ticket_prefix == PREFIX).trip_links, 0)

	def test_deleted_load_type_not_re_added(self):
		from upande_coffee.weighbridge.setup import ensure_load_types

		settings = frappe.get_doc("Sensor Settings")
		settings.load_types = [r for r in settings.load_types if r.load_type != INTERNAL]
		settings.save(ignore_permissions=True)
		ensure_load_types()
		self.assertNotIn(INTERNAL, [r.load_type for r in frappe.get_doc("Sensor Settings").load_types])

	# --- Task 5: downstream auto-submit, drying assignment self-submit, bin → bin
	def estate_order(self):
		so = frappe.get_doc({"doctype": "Sales Order", "customer": internal_customer(), "company": "Kaitet Ltd.",
			"transaction_date": today(), "delivery_date": today(),
			"items": [{"item_code": "Coffee Grade AA", "qty": 1, "rate": 1,
				"warehouse": frappe.db.get_single_value("Coffee Settings", "milled_store_warehouse")}]})
		so.flags.ignore_mandatory = True
		so.custom_outturn_number = f"WBT{frappe.generate_hash(length=5)}"
		so.insert()
		so.submit()  # the weekly estate order is submitted (estate_order.py); intakes refuse draft bookings
		return so

	def test_auto_allocated_internal_intake_is_submitted(self):
		receive_into_bin(P1, "BIN 1 - KL", 5000)
		before = bin_qty(P1, "BIN 1 - KL")
		so = self.estate_order()
		t = push_ticket(INTERNAL, 9000, 4000)  # net 5000
		frappe.flags.weighbridge_auto = True  # as the auto path does
		try:
			d = alloc(t, [{"parchment_type": P1, "qty_kg": 5000, "warehouse": "BIN 1 - KL"}],
				sales_order=so.name, auto_allocated=1)
			d.submit()
		finally:
			frappe.flags.weighbridge_auto = False
		intake = frappe.get_doc("Coffee Intake", d.coffee_intake)
		self.assertEqual(intake.docstatus, 1)
		self.assertTrue(intake.intake_stock_entry)
		self.assertEqual(bin_qty(P1, "BIN 1 - KL"), before - 5000)
		se = intake.intake_stock_entry
		d.cancel()
		self.assertEqual(frappe.db.get_value("Coffee Intake", intake.name, "docstatus"), 2)  # kept, cancelled
		self.assertEqual(frappe.db.get_value("Stock Entry", se, "docstatus"), 2)
		self.assertEqual(bin_qty(P1, "BIN 1 - KL"), before)
		self.assertEqual(frappe.db.get_value("Weighbridge Ticket", t, "allocation_status"), "To Allocate")

	def test_office_internal_intake_stays_draft(self):
		so = self.estate_order()
		t = push_ticket(INTERNAL, 9000, 4000)
		d = alloc(t, [{"parchment_type": P1, "qty_kg": 5000, "warehouse": "BIN 1 - KL"}], sales_order=so.name)
		d.submit()
		self.assertEqual(frappe.db.get_value("Coffee Intake", d.coffee_intake, "docstatus"), 0)
		self.assertFalse(frappe.db.get_value("Coffee Intake", d.coffee_intake, "intake_stock_entry"))

	def test_drying_removal_submits_da_when_all_types_off(self):
		da = make_da(["P1"])
		table = da.table_assignments[0].drying_table
		t = push_ticket("Tables → storage bins", 3200, 2500)  # net 700
		alloc(t, [{"coffee_type": "P1", "qty_kg": 700, "warehouse": "BIN 1 - KL", "emptied_tables": table}],
			drying_assignment=da.name).submit()
		da.reload()
		self.assertEqual((da.docstatus, da.drying_status, da.completed_drying), (1, "Completed", 1))
		self.assertFalse(da.linked_repack_entry)  # every kg already left in the trip

	def test_cancelling_closing_allocation_reopens_da(self):
		# Cancelling the allocation undoes its take-off, even the trip that closed the batch.
		da = make_da(["P1"])
		table = da.table_assignments[0].drying_table
		tables = frappe.db.get_single_value("Coffee Settings", "drying_tables_warehouse")
		before, tables_before = bin_qty(P1, "BIN 1 - KL"), bin_qty(P1, tables)
		t = push_ticket("Tables → storage bins", 3200, 2500)
		d = alloc(t, [{"coffee_type": "P1", "qty_kg": 700, "warehouse": "BIN 1 - KL", "emptied_tables": table}],
			drying_assignment=da.name)
		d.submit()
		self.assertEqual(bin_qty(P1, "BIN 1 - KL"), before + 700)
		da.reload()
		self.assertEqual(da.docstatus, 1)
		entry = da.early_removals[0].stock_entry
		frappe.get_doc(d.doctype, d.name).cancel()
		da.reload()
		self.assertEqual((da.docstatus, da.drying_status, da.completed_drying), (0, "In Progress", 0))
		self.assertEqual(len(da.early_removals), 0)
		self.assertEqual(frappe.db.get_value("Stock Entry", entry, "docstatus"), 2)
		self.assertEqual(bin_qty(P1, "BIN 1 - KL"), before)
		self.assertEqual(bin_qty(P1, tables), tables_before)  # the wet kg is back on the tables
		self.assertEqual(takeoff.still_on(da)["P1"]["tables_on"], [table])
		self.assertTrue(frappe.db.exists("Comment", {"reference_doctype": "Drying Assignment",
			"reference_name": da.name, "content": ["like", f"%Reopened%{entry}%"]}))
		self.assertEqual(frappe.db.get_value("Weighbridge Ticket", t, "allocation_status"), "To Allocate")

	def test_cancelling_self_submitted_da_directly_reverses_everything(self):
		da = make_da(["P1"])
		table = da.table_assignments[0].drying_table
		before = bin_qty(P1, "BIN 1 - KL")
		t = push_ticket("Tables → storage bins", 3200, 2500)
		d = alloc(t, [{"coffee_type": "P1", "qty_kg": 700, "warehouse": "BIN 1 - KL", "emptied_tables": table}],
			drying_assignment=da.name)
		d.submit()
		da.reload()
		entries = [r.stock_entry for r in da.early_removals] + [da.load_stock_entry]
		self.assertEqual(len(entries), 2)
		da.cancel()  # the submitted allocation does not block it
		self.assertEqual([frappe.db.get_value("Stock Entry", e, "docstatus") for e in entries], [2, 2])
		self.assertEqual(bin_qty(P1, "BIN 1 - KL"), before)
		d.reload()
		d.cancel()  # the cancelled assignment is not edited; the ticket is free again
		self.assertEqual(frappe.db.get_value("Weighbridge Ticket", t, "allocation_status"), "To Allocate")
		self.assertEqual(bin_qty(P1, "BIN 1 - KL"), before)

	def test_cancel_refused_when_a_later_trip_closed_the_da(self):
		frappe.db.delete("Coffee Bin Setting", {"parent": "Coffee Settings"})  # bin type check off
		da = make_da(["P1", "P2"])
		table = da.table_assignments[0].drying_table
		t1 = push_ticket("Tables → storage bins", 3200, 2500)
		d1 = alloc(t1, [{"coffee_type": "P1", "qty_kg": 700, "warehouse": "BIN 1 - KL", "emptied_tables": table}],
			drying_assignment=da.name)
		d1.submit()
		t2 = push_ticket("Tables → storage bins", 3000, 2600)
		alloc(t2, [{"coffee_type": "P2", "qty_kg": 400, "warehouse": "BIN 1 - KL", "emptied_tables": table}],
			drying_assignment=da.name).submit()
		da.reload()
		self.assertEqual(da.docstatus, 1)
		with self.assertRaisesRegex(frappe.ValidationError, t2):
			frappe.get_doc(d1.doctype, d1.name).cancel()

	def test_two_types_on_one_truck_both_undone_on_cancel(self):
		from upande_coffee import parchment

		frappe.db.delete("Coffee Bin Setting", {"parent": "Coffee Settings"})  # bin type check off
		p2 = parchment.item_for_type(parchment.parchment_type_for("P2"))
		da = make_da(["P1", "P2"])
		table = da.table_assignments[0].drying_table
		b1, b2 = bin_qty(P1, "BIN 1 - KL"), bin_qty(p2, "BIN 3 - KL")
		t = push_ticket("Tables → storage bins", 3200, 2500)  # net 700
		d = alloc(t, [{"coffee_type": "P1", "qty_kg": 400, "warehouse": "BIN 1 - KL", "emptied_tables": table},
			{"coffee_type": "P2", "qty_kg": 300, "warehouse": "BIN 3 - KL", "emptied_tables": table}],
			drying_assignment=da.name)
		d.submit()
		da.reload()
		self.assertEqual([(r.coffee_type, r.weighbridge_ticket) for r in da.early_removals], [("P1", t), ("P2", t)])
		self.assertEqual(da.docstatus, 1)  # the second row closed it
		entries = [r.stock_entry for r in da.early_removals]
		self.assertEqual(bin_qty(P1, "BIN 1 - KL"), b1 + 400)
		frappe.get_doc(d.doctype, d.name).cancel()
		da.reload()
		self.assertEqual((da.docstatus, len(da.early_removals)), (0, 0))
		self.assertEqual([frappe.db.get_value("Stock Entry", e, "docstatus") for e in entries], [2, 2])
		self.assertEqual((bin_qty(P1, "BIN 1 - KL"), bin_qty(p2, "BIN 3 - KL")), (b1, b2))

	def test_two_types_on_one_item_both_must_come_off(self):
		from upande_coffee import parchment

		# P4 and Honey have no items of their own: both fall back to the Coffee
		# Settings parchment item. One of them off the tables is not both.
		for name in ("P4", "Honey"):
			if not frappe.db.exists("Parchment Type", name):
				frappe.get_doc({"doctype": "Parchment Type", "parchment_type_name": name, "kg_per_debe": 10}).insert()
		parchment.clear_cache()
		self.assertEqual(parchment.item_for_type("P4"), parchment.item_for_type("Honey"))
		frappe.db.delete("Coffee Bin Setting", {"parent": "Coffee Settings"})  # bin type check off
		da = make_da(["P4", "Honey"])
		table = da.table_assignments[0].drying_table
		t = push_ticket("Tables → storage bins", 3200, 2500)
		alloc(t, [{"coffee_type": "P4", "qty_kg": 700, "warehouse": "BIN 3 - KL", "emptied_tables": table}],
			drying_assignment=da.name).submit()
		da.reload()
		self.assertEqual(da.docstatus, 0)
		t2 = push_ticket("Tables → storage bins", 3000, 2600)
		alloc(t2, [{"coffee_type": "Honey", "qty_kg": 400, "warehouse": "BIN 3 - KL", "emptied_tables": table}],
			drying_assignment=da.name).submit()
		da.reload()
		self.assertEqual(da.docstatus, 1)

	def test_drying_removal_leaves_da_open_while_a_type_is_on_the_tables(self):
		da = make_da(["P1", "P2"])
		table = da.table_assignments[0].drying_table
		t = push_ticket("Tables → storage bins", 3200, 2500)
		alloc(t, [{"coffee_type": "P1", "qty_kg": 700, "warehouse": "BIN 1 - KL", "emptied_tables": table}],
			drying_assignment=da.name).submit()
		da.reload()
		self.assertEqual(da.docstatus, 0)
		self.assertEqual([r.coffee_type for r in da.early_removals], ["P1"])
		self.assertEqual(takeoff.still_on(da)["P1"]["tables_on"], [])
		self.assertEqual(takeoff.still_on(da)["P2"]["tables_on"], [table])

	def test_drying_trip_moves_stock_on_submit(self):
		da = make_da(["P1"])
		before = bin_qty(P1, "BIN 1 - KL")
		t = push_ticket("Tables → storage bins", 3200, 2500)  # net 700
		d = alloc(t, [{"coffee_type": "P1", "qty_kg": 700, "warehouse": "BIN 1 - KL", "emptied_tables": ""}],
			drying_assignment=da.name)
		d.submit()
		self.assertEqual(bin_qty(P1, "BIN 1 - KL"), before + 700)
		da.reload()
		self.assertEqual(da.docstatus, 0)
		self.assertEqual([(r.weighbridge_ticket, r.final_weight_kg) for r in da.early_removals], [(t, 700)])
		d.reload()
		self.assertEqual(d.stock_entry, da.early_removals[0].stock_entry)

	def test_drying_trip_ticking_last_table_closes_da(self):
		da = make_da(["P1"])
		table = da.table_assignments[0].drying_table
		t = push_ticket("Tables → storage bins", 3200, 2500)
		alloc(t, [{"coffee_type": "P1", "qty_kg": 700, "warehouse": "BIN 1 - KL", "emptied_tables": table}],
			drying_assignment=da.name).submit()
		da.reload()
		self.assertEqual(da.docstatus, 1)

	def test_drying_trip_ticking_last_table_closes_type(self):
		da = make_da(["P1", "P2"])
		table = da.table_assignments[0].drying_table
		t = push_ticket("Tables → storage bins", 3200, 2500)
		alloc(t, [{"coffee_type": "P1", "qty_kg": 700, "warehouse": "BIN 1 - KL", "emptied_tables": table}],
			drying_assignment=da.name).submit()
		da.reload()
		self.assertEqual(takeoff.still_on(da)["P1"]["tables_on"], [])
		self.assertEqual(da.docstatus, 0)

	def test_trip_posts_on_the_allocation_date(self):
		from frappe.utils import add_days

		da = make_da(["P1"])
		frappe.db.set_value("Drying Assignment", da.name, "start_date", add_days(today(), -3))
		t = push_ticket("Tables → storage bins", 3200, 2500)
		d = alloc(t, [{"coffee_type": "P1", "qty_kg": 700, "warehouse": "BIN 1 - KL"}], drying_assignment=da.name,
			posting_date=add_days(today(), -1))
		d.submit()
		d.reload()
		self.assertEqual(str(frappe.db.get_value("Stock Entry", d.stock_entry, "posting_date")), add_days(today(), -1))

	def test_cancel_allocation_undoes_its_trip(self):
		da = make_da(["P1"])
		before = bin_qty(P1, "BIN 1 - KL")
		t = push_ticket("Tables → storage bins", 3200, 2500)
		d = alloc(t, [{"coffee_type": "P1", "qty_kg": 700, "warehouse": "BIN 1 - KL"}], drying_assignment=da.name)
		d.submit()
		entry = d.stock_entry
		d.reload()
		d.cancel()
		self.assertEqual(frappe.db.get_value("Stock Entry", entry, "docstatus"), 2)
		self.assertEqual(bin_qty(P1, "BIN 1 - KL"), before)
		da.reload()
		self.assertEqual(len(da.early_removals), 0)
		self.assertEqual(frappe.db.get_value("Weighbridge Ticket", t, "allocation_status"), "To Allocate")

	def test_cancel_refused_while_later_trip_exists(self):
		da = make_da(["P1"])
		t1 = push_ticket("Tables → storage bins", 3000, 2600)
		d1 = alloc(t1, [{"coffee_type": "P1", "qty_kg": 400, "warehouse": "BIN 1 - KL"}], drying_assignment=da.name)
		d1.submit()
		t2 = push_ticket("Tables → storage bins", 2900, 2600)
		alloc(t2, [{"coffee_type": "P1", "qty_kg": 300, "warehouse": "BIN 1 - KL"}], drying_assignment=da.name).submit()
		with self.assertRaisesRegex(frappe.ValidationError, t2):
			frappe.get_doc(d1.doctype, d1.name).cancel()

	def test_trip_refused_when_type_all_off(self):
		da = make_da(["P1", "P2"])
		table = da.table_assignments[0].drying_table
		t1 = push_ticket("Tables → storage bins", 3200, 2500)
		alloc(t1, [{"coffee_type": "P1", "qty_kg": 700, "warehouse": "BIN 1 - KL", "emptied_tables": table}],
			drying_assignment=da.name).submit()
		t2 = push_ticket("Tables → storage bins", 3000, 2600)
		d = alloc(t2, [{"coffee_type": "P1", "qty_kg": 400, "warehouse": "BIN 1 - KL"}], drying_assignment=da.name)
		with self.assertRaisesRegex(frappe.ValidationError, da.name):
			d.submit()

	def test_type_needing_two_trips_waits_for_last_table(self):
		# one type can need several trips; the assignment closes only on the trip that ticks its last table.
		da = make_da(["P1"])
		table = da.table_assignments[0].drying_table
		t1 = push_ticket("Tables → storage bins", 3000, 2600)  # net 400
		alloc(t1, [{"coffee_type": "P1", "qty_kg": 400, "warehouse": "BIN 1 - KL"}], drying_assignment=da.name).submit()
		da.reload()
		self.assertEqual(da.docstatus, 0)  # a trip, but no table ticked empty
		t2 = push_ticket("Tables → storage bins", 2900, 2600)  # net 300
		d2 = alloc(t2, [{"coffee_type": "P1", "qty_kg": 300, "warehouse": "BIN 1 - KL", "emptied_tables": table}],
			drying_assignment=da.name)
		d2.submit()
		da.reload()
		self.assertEqual((da.docstatus, da.drying_status, da.completed_drying), (1, "Completed", 1))
		self.assertEqual(sorted(r.final_weight_kg for r in da.early_removals), [300, 400])

	def test_bin_transfer_moves_stock_and_cancel_reverses(self):
		receive_into_bin(P1, "BIN 6 - KL", 1000)
		src, dst = bin_qty(P1, "BIN 6 - KL"), bin_qty(P1, "BIN 1 - KL")
		t = push_ticket(BIN_TO_BIN, 3000, 2200)  # net 800
		d = alloc(t, [{"parchment_type": P1, "warehouse": "BIN 6 - KL"}], to_warehouse="BIN 1 - KL")
		self.assertEqual((d.handler, d.allocated_kg, d.difference_kg), ("Coffee Bin Transfer", 800, 0))
		d.submit()
		d.reload()
		se = frappe.get_doc("Stock Entry", d.stock_entry)
		self.assertEqual((se.docstatus, se.stock_entry_type), (1, "Material Transfer"))
		self.assertEqual([(r.item_code, r.qty, r.s_warehouse, r.t_warehouse) for r in se.items],
			[(P1, 800, "BIN 6 - KL", "BIN 1 - KL")])
		self.assertEqual((bin_qty(P1, "BIN 6 - KL"), bin_qty(P1, "BIN 1 - KL")), (src - 800, dst + 800))
		self.assertEqual(frappe.db.get_value("Weighbridge Ticket", t, "allocation_status"), "Allocated")
		d.cancel()
		self.assertEqual(frappe.db.get_value("Stock Entry", se.name, "docstatus"), 2)
		self.assertEqual((bin_qty(P1, "BIN 6 - KL"), bin_qty(P1, "BIN 1 - KL")), (src, dst))
		self.assertEqual(frappe.db.get_value("Weighbridge Ticket", t, "allocation_status"), "To Allocate")

	def test_bin_transfer_refuses_wrong_type_bin(self):
		t = push_ticket(BIN_TO_BIN, 3000, 2200)
		with self.assertRaisesRegex(frappe.ValidationError, "holds P2"):
			alloc(t, [{"parchment_type": P1, "warehouse": "BIN 6 - KL"}], to_warehouse="BIN 2 - KL")
		with self.assertRaises(frappe.ValidationError):
			alloc(t, [{"parchment_type": P1, "warehouse": "BIN 6 - KL"}])  # no target bin
		with self.assertRaises(frappe.ValidationError):
			alloc(t, [{"parchment_type": P1, "warehouse": "BIN 1 - KL"}], to_warehouse="BIN 1 - KL")

	def test_bin_to_bin_added_once_on_seeded_site(self):
		from upande_coffee.weighbridge.setup import ensure_load_types

		def drop():
			settings = frappe.get_doc("Sensor Settings")
			settings.load_types = [r for r in settings.load_types if r.load_type != BIN_TO_BIN]
			settings.save(ignore_permissions=True)

		# a site seeded before Bin → bin existed: it is added on the next migrate
		drop()
		frappe.db.set_single_value("Coffee Settings", "bin_to_bin_seeded", 0)
		ensure_load_types()
		row = next((r for r in frappe.get_doc("Sensor Settings").load_types if r.load_type == BIN_TO_BIN), None)
		self.assertIsNotNone(row)
		self.assertEqual((row.crop, row.direction, row.allocation_handler, row.color, row.link_kind, row.link_label,
			row.ask_bags, row.ask_batch), ("Coffee", "Incoming", "Coffee Bin Transfer", "#8a6437", "bin_pair",
			"From / to bin", 0, 0))
		self.assertEqual(frappe.db.get_single_value("Coffee Settings", "bin_to_bin_seeded", cache=False), 1)
		# deleted by the site afterwards: not added again
		drop()
		ensure_load_types()
		self.assertNotIn(BIN_TO_BIN, [r.load_type for r in frappe.get_doc("Sensor Settings").load_types])

	def test_print_defaults_missing_logo_still_seeds_company(self):
		# T12: a missing app image must not stop the company name being seeded.
		from unittest.mock import patch

		from upande_coffee.weighbridge import setup

		frappe.db.set_single_value("Sensor Settings", {"print_logo": "", "print_company_name": ""})
		frappe.db.delete("File", {"attached_to_doctype": "Sensor Settings", "file_name": setup.DEFAULT_LOGO})
		with patch.object(frappe, "get_app_path", return_value="/nonexistent/endebess_coffee_logo.png"):
			setup.ensure_print_defaults()
		self.assertFalse(frappe.db.get_single_value("Sensor Settings", "print_logo", cache=False))
		self.assertEqual(frappe.db.get_single_value("Sensor Settings", "print_company_name", cache=False),
			"Endebess Coffee")

	def test_print_defaults_seed_logo_once(self):
		from upande_coffee.weighbridge import setup

		def logo_files():
			return frappe.get_all("File", filters={"attached_to_doctype": "Sensor Settings",
				"file_name": ("like", "endebess\\_coffee\\_logo%")}, pluck="name")

		before = set(logo_files())
		app_bytes = open(frappe.get_app_path("upande_coffee", "public", "images", "endebess_coffee_logo.png"), "rb").read()
		frappe.db.set_single_value("Sensor Settings", {"print_logo": "", "print_company_name": ""})
		frappe.clear_document_cache("Sensor Settings", "Sensor Settings")
		try:
			self.assertIn(setup.ensure_print_defaults, setup.AFTER_MIGRATE_STEPS)
			setup.ensure_print_defaults()
			url = frappe.db.get_single_value("Sensor Settings", "print_logo", cache=False)
			self.assertTrue(url)
			# the same public URL can also back a copy attached elsewhere (Coffee Settings' weighbridge tab)
			f = frappe.get_doc("File", {"file_url": url, "attached_to_doctype": "Sensor Settings"})
			self.assertEqual((f.is_private, f.attached_to_doctype, f.attached_to_name),
				(0, "Sensor Settings", "Sensor Settings"))
			self.assertEqual(f.get_content(), app_bytes)
			self.assertEqual(frappe.db.get_single_value("Sensor Settings", "print_company_name", cache=False),
				"Endebess Coffee")
			files = set(logo_files())
			# re-run: nothing new, nothing changed
			setup.ensure_print_defaults()
			self.assertEqual(set(logo_files()), files)
			self.assertEqual(frappe.db.get_single_value("Sensor Settings", "print_logo", cache=False), url)
			# blanked again while the seeded File is still there: it is reused, not copied
			frappe.db.set_single_value("Sensor Settings", "print_logo", "")
			setup.ensure_print_defaults()
			self.assertEqual(set(logo_files()), files)
			self.assertEqual(frappe.db.get_single_value("Sensor Settings", "print_logo", cache=False), url)
			# a farm's own values are never overwritten
			frappe.db.set_single_value("Sensor Settings", {"print_logo": "/files/other_farm.png",
				"print_company_name": "Other Farm"})
			setup.ensure_print_defaults()
			self.assertEqual(frappe.db.get_single_value("Sensor Settings", "print_logo", cache=False),
				"/files/other_farm.png")
			self.assertEqual(frappe.db.get_single_value("Sensor Settings", "print_company_name", cache=False),
				"Other Farm")
			self.assertEqual(set(logo_files()), files)
		finally:
			for name in set(logo_files()) - before:  # removes the copy written to disk
				frappe.delete_doc("File", name, ignore_permissions=True, force=True)


BIN_TO_BIN = "Bin → bin"


def bin_qty(item, warehouse):
	return frappe.utils.flt(frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty"), 3)


def receive_into_bin(item, warehouse, kg):
	from upande_coffee.stock import apply_coffee_defaults

	se = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "company": "Kaitet Ltd.",
		"items": [{"item_code": item, "qty": kg, "t_warehouse": warehouse, "uom": "Kilogram",
			"allow_zero_valuation_rate": 1, "basic_rate": 0}]})
	apply_coffee_defaults(se)
	se.insert(ignore_permissions=True)
	se.submit()
	return se


def make_da(types):
	"""A draft Drying Assignment with 1 debe of each type on a table with room."""
	from upande_coffee.upande_coffee.doctype.drying_assignment.drying_assignment import get_available_tables

	batch = frappe.db.get_value("Batch", {"item": frappe.db.get_single_value("Coffee Settings", "cherry_item")})
	table = next(t["name"] for t in get_available_tables() if t["free_debes"] >= len(types))
	da = frappe.get_doc({"doctype": "Drying Assignment", "batch": batch, "start_date": today(),
		"drying_status": "In Progress", "removal_mode": "Per Coffee Type",
		"table_assignments": [{"drying_table": table, "coffee_type": t, "debes_quantity": 1} for t in types]})
	da.insert()
	return da
