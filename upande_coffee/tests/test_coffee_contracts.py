# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Estate coffee sales contracts. Helpers at the top are reused by the later contract test modules."""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today

from upande_coffee.api import bookingapi, contractapi
from upande_coffee.sales.setup import after_migrate

ROLE = "Coffee Harvest Manager"
GRADE = "Coffee Grade AA"


def _settings():
	return frappe.get_cached_doc("Coffee Settings")


def estate_store():
	return _settings().milled_store_warehouse


def site_estate_outturn():
	"""First submitted estate Outturn Statement on the site: the template test outturns are copied from
	(skip when there is none). Its own lots are never used: the site's data on them changes."""
	from upande_coffee.ownership import outturn_owners

	for name in frappe.get_all("Outturn Statement", filters={"docstatus": 1}, pluck="name", order_by="creation asc"):
		if "estate" in outturn_owners(frappe.get_doc("Outturn Statement", name)):
			return name
	raise unittest_skip("no submitted estate Outturn Statement on this site")


def second_estate_outturn(name=None):
	"""A fresh submitted estate outturn (a copy of the site's, children included), written straight to the DB
	inside the test's savepoint, so its lots ({outturn}-{grade} batches) hold only what the test puts in."""
	name = name or f"TESTOT-{frappe.generate_hash(length=6).upper()}"
	if not frappe.db.exists("Outturn Statement", name):
		doc = frappe.copy_doc(frappe.get_doc("Outturn Statement", site_estate_outturn()))
		doc.name = name
		doc.docstatus = 1
		for f in ("outturn_number", "linked_delivery_note"):
			if doc.meta.has_field(f):
				doc.set(f, name if f == "outturn_number" else None)
		doc.db_insert()
		for child in doc.get_all_children():
			child.parent, child.docstatus = name, 1
			child.db_insert()
	return name


_test_outturn = {"name": None}


def estate_outturn():
	"""This test's own estate outturn: made on first use and gone with the test's savepoint rollback, so every
	test's lots start empty whatever else is on the site."""
	if not (_test_outturn["name"] and frappe.db.exists("Outturn Statement", _test_outturn["name"])):
		_test_outturn["name"] = second_estate_outturn()
	return _test_outturn["name"]


def unittest_skip(reason):
	import unittest

	return unittest.SkipTest(reason)


def make_lot(outturn, item_code, kg):
	"""Batch {outturn}-{item_code}, with kg of it received into the estate clean store. Returns the batch name."""
	batch = f"{outturn}-{item_code}"
	# grades are batched on live (dev/_parity.py); some bench sites still have them unbatched
	if not frappe.db.get_value("Item", item_code, "has_batch_no"):
		frappe.db.set_value("Item", item_code, "has_batch_no", 1)
		frappe.clear_document_cache("Item", item_code)
	if not frappe.db.exists("Batch", batch):
		frappe.get_doc({"doctype": "Batch", "batch_id": batch, "item": item_code}).insert(ignore_permissions=True)
	store = estate_store()
	company = frappe.db.get_value("Warehouse", store, "company")
	se = frappe.get_doc({
		"doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "company": company,
		"posting_date": today(), "to_warehouse": store,
		"items": [{"item_code": item_code, "t_warehouse": store, "qty": kg, "basic_rate": 1,
			"use_serial_batch_fields": 1, "batch_no": batch}],
	})
	se.insert(ignore_permissions=True)
	se.submit()
	return batch


def buyer(currency="USD"):
	"""A customer that has a party account in this currency for the estate store's company."""
	company = frappe.db.get_value("Warehouse", estate_store(), "company")
	account = frappe.db.get_value("Account", {"company": company, "account_type": "Receivable",
		"is_group": 0, "account_currency": currency}, "name")
	if not account:
		raise unittest_skip(f"no {currency} receivable account for {company}")
	name = f"Test Coffee Buyer {currency}"
	if not frappe.db.exists("Customer", name):
		frappe.get_doc({"doctype": "Customer", "customer_name": name, "customer_type": "Company",
			"default_currency": currency,
			"default_price_list": frappe.db.get_value("Price List", {"selling": 1, "currency": currency, "enabled": 1}, "name")
				or frappe.db.get_value("Price List", {"selling": 1, "enabled": 1}, "name"),
			"customer_group": frappe.db.get_single_value("Selling Settings", "customer_group")
				or frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
			"territory": frappe.db.get_single_value("Selling Settings", "territory")
				or frappe.db.get_value("Territory", {"is_group": 0}, "name"),
			"accounts": [{"company": company, "account": account}]}).insert(ignore_permissions=True)
	return name


def harvest_manager():
	"""An enabled user holding Coffee Harvest Manager (created if missing)."""
	email = "test-harvest-manager@example.com"
	if not frappe.db.exists("User", email):
		frappe.get_doc({"doctype": "User", "email": email, "first_name": "Test Harvest Manager",
			"send_welcome_email": 0, "enabled": 1}).insert(ignore_permissions=True)
	user = frappe.get_doc("User", email)
	if not user.enabled:
		user.enabled = 1
	if ROLE not in [r.role for r in user.roles]:
		user.append("roles", {"role": ROLE})
	user.save(ignore_permissions=True)
	return email


def draft_order(customer, business_unit, item_code, qty, rate, warehouse=None, **extra):
	company = frappe.db.get_value("Warehouse", estate_store(), "company")
	so = frappe.get_doc({
		"doctype": "Sales Order", "company": company, "customer": customer, "business_unit": business_unit,
		"transaction_date": today(), "delivery_date": add_days(today(), 7),
		"items": [{"item_code": item_code, "qty": qty, "rate": rate, "warehouse": warehouse or estate_store(),
			"delivery_date": add_days(today(), 7)}],
		**extra,
	})
	so.insert(ignore_permissions=True)
	return so


class TestContractSetup(IntegrationTestCase):
	def test_fields_exist(self):
		for dt, f in [("Sales Order", "custom_coffee_sale"), ("Sales Order", "custom_coffee_contract"),
				("Delivery Note", "custom_dispatch_permit"), ("Delivery Note", "custom_dispatch_destination")]:
			self.assertTrue(frappe.get_meta(dt).has_field(f), f"{dt}.{f}")
			self.assertIn("endebess", frappe.get_meta(dt).get_field(f).depends_on or "")
		self.assertFalse([f for f in frappe.get_all("Custom Field",
				filters={"dt": ["in", ["Sales Order Item", "Delivery Note Item"]]}, pluck="fieldname")
			if f in ("custom_coffee_sale", "custom_coffee_contract", "custom_lot_batch", "custom_released_kg")])

	def test_contract_fields_in_coffee_tab(self):
		names = [d.fieldname for d in frappe.get_meta("Sales Order").fields]
		tab = names.index("custom_endebess_tab")
		self.assertGreater(names.index("custom_coffee_contract"), tab)
		self.assertGreater(names.index("custom_coffee_sale"), tab)
		# still inside the tab: no later Tab Break between the tab and the fields
		tabs = [i for i, d in enumerate(frappe.get_meta("Sales Order").fields) if d.fieldtype == "Tab Break" and i > tab]
		for f in ("custom_coffee_contract", "custom_coffee_sale"):
			self.assertTrue(not tabs or names.index(f) < tabs[0], f)

	def test_dn_fields_after_weighbridge_ticket(self):
		names = [d.fieldname for d in frappe.get_meta("Delivery Note").fields]
		after = ["weighbridge_ticket", "custom_weighbridge_ticket_no", "custom_dispatch_permit", "custom_dispatch_destination",
			"custom_dispatch_approval", "custom_dispatch_approvals", "custom_approval_fingerprint"]
		start = names.index("weighbridge_ticket")
		self.assertEqual(names[start:start + len(after)], after)

	def test_roses_order_untouched(self):
		# Roses orders are validated by the packhouse app (stem length, boxes), so run our hook on an
		# in-memory Roses order: it must change nothing on it.
		from upande_coffee.selling_hooks import sync_endebess_service_items

		so = frappe.new_doc("Sales Order")
		so.update({"customer": buyer("USD"), "business_unit": "Roses", "transaction_date": today()})
		so.append("items", {"item_code": GRADE, "qty": 1, "rate": 10})
		before = so.as_dict().copy()
		sync_endebess_service_items(so)
		self.assertFalse(so.get("custom_coffee_sale"))
		self.assertFalse(so.get("custom_coffee_contract"))
		self.assertFalse(so.get("custom_outturn_number"))
		self.assertEqual(len(so.items), 1)
		self.assertEqual(so.as_dict(), before)

	def test_lot_outturn(self):
		self.assertEqual(contractapi.lot_outturn("10EM0001-Coffee Grade AB", "Coffee Grade AB"), "10EM0001")
		self.assertEqual(contractapi.lot_outturn("99EM0001-1-Coffee Grade AA", "Coffee Grade AA"), "99EM0001-1")

	def test_stock_reservation_on_auto_off(self):
		after_migrate()
		self.assertEqual(frappe.db.get_single_value("Stock Settings", "enable_stock_reservation"), 1)
		self.assertEqual(frappe.db.get_single_value("Stock Settings", "auto_reserve_stock"), 0)

	def test_stock_reservation_left_off_with_negative_stock(self):
		# ERPNext refuses stock reservation together with negative stock: skip (and log), never force it on
		from upande_coffee.sales.setup import ensure_stock_reservation

		was = {f: frappe.db.get_single_value("Stock Settings", f, cache=False)
			for f in ("allow_negative_stock", "enable_stock_reservation")}
		try:
			frappe.db.set_single_value("Stock Settings", {"allow_negative_stock": 1, "enable_stock_reservation": 0})
			ensure_stock_reservation()
			self.assertEqual(frappe.db.get_single_value("Stock Settings", "enable_stock_reservation", cache=False), 0)
		finally:
			frappe.db.set_single_value("Stock Settings", was)
			frappe.clear_document_cache("Stock Settings", "Stock Settings")

	def test_harvest_manager_can_create_orders_and_reservations(self):
		after_migrate()
		u = harvest_manager()
		self.assertTrue(frappe.has_permission("Sales Order", "submit", user=u))
		self.assertTrue(frappe.has_permission("Stock Reservation Entry", "create", user=u))

	def test_non_coffee_roles_unchanged(self):
		after_migrate()
		roles = frappe.get_all("Custom DocPerm", filters={"parent": "Sales Order"}, pluck="role")
		self.assertEqual(roles.count(ROLE), 1)
		# running it again adds nothing
		after_migrate()
		self.assertEqual(frappe.get_all("Custom DocPerm", filters={"parent": "Sales Order"}, pluck="role").count(ROLE), 1)

	def test_contract_order_is_not_a_booking(self):
		so = draft_order(buyer("USD"), "Endebess Coffee", GRADE, 10, 5, custom_coffee_sale=1)
		self.assertFalse(so.get("custom_outturn_number"))
		self.assertEqual([i.item_code for i in so.items], [GRADE])
		self.assertNotIn(so.name, [b["name"] for b in bookingapi.list_bookings(limit=500)])


class TestAllocate(IntegrationTestCase):
	# each test starts from the same stock: the lot batch is shared ({outturn}-{grade}), so undo every test
	def setUp(self):
		frappe.db.savepoint("contract_test")

	def tearDown(self):
		frappe.set_user("Administrator")
		try:
			frappe.db.rollback(save_point="contract_test")
		except Exception:
			# MariaDB already rolled the whole transaction back ("Record has changed since last read")
			frappe.db.rollback()

	def test_estate_lots_lists_free_kg(self):
		b = make_lot(estate_outturn(), GRADE, 300)
		lot = next(l for l in contractapi.estate_lots() if l["batch"] == b)
		self.assertEqual((lot["in_store_kg"], lot["held_kg"], lot["free_kg"]), (300, 0, 300))

	def test_allocate_holds_exact_batch_as_harvest_manager(self):
		after_migrate()  # the role's permissions
		b = make_lot(estate_outturn(), GRADE, 300); c = buyer()
		frappe.set_user(harvest_manager())
		so = frappe.get_doc("Sales Order", contractapi.allocate(c, "TEST-1", {GRADE: 4.5}, [{"batch": b, "kg": 200}]))
		self.assertEqual((so.docstatus, so.custom_coffee_sale, so.custom_coffee_contract), (1, 1, "TEST-1"))
		self.assertEqual((so.items[0].qty, so.items[0].rate), (200, 4.5))
		sre = frappe.get_all("Stock Reservation Entry", filters={"voucher_no": so.name, "docstatus": 1}, pluck="name")
		self.assertEqual(len(sre), 1)
		self.assertEqual([(e.batch_no, e.qty) for e in frappe.get_doc("Stock Reservation Entry", sre[0]).sb_entries], [(b, 200)])
		lot = next(l for l in contractapi.estate_lots() if l["batch"] == b)
		self.assertEqual((lot["held_kg"], lot["free_kg"]), (200, 100))
		self.assertEqual([(h["contract"], h["customer"], h["sales_order"], h["kg"]) for h in lot["held_for"]],
			[("TEST-1", c, so.name, 200)])
		self.assertEqual(contractapi.row_lot(so.items[0].name), {"batch": b, "outturn": estate_outturn(),
			"item_code": GRADE, "held_kg": 200, "delivered_kg": 0})
		self.assertIn({"contract": "TEST-1", "currency": so.currency, "orders": [so.name]}, contractapi.buyer_contracts(c))

	def test_allocate_more_than_free_refused(self):
		b = make_lot(estate_outturn(), GRADE, 300); c = buyer()
		contractapi.allocate(c, "TEST-1", {GRADE: 4.5}, [{"batch": b, "kg": 200}])
		n = frappe.db.count("Sales Order")
		with self.assertRaisesRegex(frappe.ValidationError, b):
			contractapi.allocate(buyer("KES"), "TEST-2", {GRADE: 4.5}, [{"batch": b, "kg": 150}])
		self.assertEqual(frappe.db.count("Sales Order"), n)

	def test_allocate_to_other_buyers_contract_refused(self):
		b = make_lot(estate_outturn(), GRADE, 300); c = buyer()
		contractapi.allocate(c, "TEST-1", {GRADE: 4.5}, [{"batch": b, "kg": 100}])
		n, sre = frappe.db.count("Sales Order"), frappe.db.count("Stock Reservation Entry")
		with self.assertRaisesRegex(frappe.ValidationError, f"TEST-1.*{c}"):
			contractapi.allocate(buyer("KES"), "TEST-1", {GRADE: 4.5}, [{"batch": b, "kg": 50}])
		self.assertEqual((frappe.db.count("Sales Order"), frappe.db.count("Stock Reservation Entry")), (n, sre))

	def test_usd_buyer_gets_usd_order(self):
		# site default currency forced to KES inside the test (restored after), as on live
		was = frappe.db.get_default("currency")
		frappe.db.set_default("currency", "KES")
		try:
			so = frappe.get_doc("Sales Order", contractapi.allocate(buyer("USD"), "TEST-1", {GRADE: 4.5},
								[{"batch": make_lot(estate_outturn(), GRADE, 100), "kg": 100}]))
			self.assertEqual(so.currency, "USD")
		finally:
			frappe.db.set_default("currency", was)
			frappe.defaults._clear_cache("__default")

	def test_grade_without_price_refused(self):
		b = make_lot(estate_outturn(), GRADE, 100)
		with self.assertRaisesRegex(frappe.ValidationError, GRADE):
			contractapi.allocate(buyer(), "TEST-1", {}, [{"batch": b, "kg": 50}])

	def test_next_contract_ref(self):
		self.assertRegex(contractapi.next_contract_ref(buyer()), r"^[A-Z]{1,4}-\d{4}-\d+$")

	def _snapshot_isolation_var(self):
		"""True when the server has innodb_snapshot_isolation (MariaDB >= 11.6)."""
		return bool(frappe.db.sql("show variables like 'innodb\\_snapshot\\_isolation'"))

	def _hold_committed_after_snapshot(self, snapshot_isolation):
		"""Two users at once: the other user's hold is committed (second DB connection) after this
		transaction took its REPEATABLE-READ snapshot. allocate must still see it and refuse, naming the
		lot. Returns the refusal message."""
		from frappe.database import get_db

		has_var = self._snapshot_isolation_var()
		if snapshot_isolation and not has_var:
			self.skipTest("server has no innodb_snapshot_isolation (MariaDB < 11.6)")
		if has_var:
			frappe.db.sql(f"set session innodb_snapshot_isolation = {'ON' if snapshot_isolation else 'OFF'}")
		b = make_lot(estate_outturn(), GRADE, 300); c = buyer()
		sre, sbe = "TEST-CONC-SRE", "TEST-CONC-SBE"
		frappe.db.sql("select count(*) from `tabStock Reservation Entry`")  # snapshot taken
		conf = frappe.conf
		db2 = get_db(socket=conf.db_socket, host=conf.db_host, port=conf.db_port,
			user=conf.db_user or conf.db_name, password=conf.db_password, cur_db_name=conf.db_name)
		db2.connect()
		try:
			db2.sql("""insert into `tabStock Reservation Entry` (name, docstatus, item_code, warehouse, voucher_type,
				voucher_no, reservation_based_on, reserved_qty, has_batch_no, creation, modified)
				values (%s, 1, %s, %s, 'Sales Order', 'TEST-CONC-SO', 'Serial and Batch', 200, 1, now(), now())""",
				(sre, GRADE, estate_store()))
			db2.sql("""insert into `tabSerial and Batch Entry` (name, parent, parenttype, parentfield, docstatus,
				batch_no, qty, delivered_qty, warehouse, creation, modified)
				values (%s, %s, 'Stock Reservation Entry', 'sb_entries', 1, %s, 200, 0, %s, now(), now())""",
				(sbe, sre, b, estate_store()))
			db2.commit()
			# a plain read in this transaction still sees the old snapshot
			self.assertFalse(frappe.db.sql("select name from `tabStock Reservation Entry` where name = %s", sre))
			with self.assertRaisesRegex(frappe.ValidationError, b) as refused:
				contractapi.allocate(c, "TEST-1", {GRADE: 4.5}, [{"batch": b, "kg": 150}])
			return str(refused.exception)
		finally:
			# end this transaction first: its share locks on the fake hold would block db2's delete
			frappe.db.rollback()
			if has_var:
				frappe.db.sql("set session innodb_snapshot_isolation = @@global.innodb_snapshot_isolation")
			try:
				db2.sql("delete from `tabSerial and Batch Entry` where name = %s", sbe)
				db2.sql("delete from `tabStock Reservation Entry` where name = %s", sre)
				db2.commit()
			finally:
				db2.close()

	def test_allocate_sees_hold_committed_after_its_snapshot(self):
		# as on MariaDB 10.x (no snapshot isolation): the locking read sees the hold, the free-kg check refuses
		self.assertIn("only 100", self._hold_committed_after_snapshot(snapshot_isolation=False))

	def test_allocate_refuses_when_snapshot_isolation_trips(self):
		# MariaDB >= 11.6 default: the locking read raises "Record has changed", turned into a refusal
		self.assertIn("changed while you were allocating", self._hold_committed_after_snapshot(snapshot_isolation=True))

	def test_contract_ref_uses_coffee_season(self):
		# season starts 1 Oct: a contract dated in January belongs to the previous year's season
		frappe.db.sql("update `tabCoffee Season` set is_active = 0")
		frappe.get_doc({"doctype": "Coffee Season", "season_name": "TEST Season 2025-26", "is_active": 1,
			"start_date": "2025-10-01", "end_date": "2026-09-30"}).insert(ignore_permissions=True)
		c = buyer()
		so = contractapi.allocate(c, "TEST-C1", {GRADE: 4.5}, [{"batch": make_lot(estate_outturn(), GRADE, 100), "kg": 100}])
		frappe.db.set_value("Sales Order", so, "transaction_date", "2026-01-15")
		self.assertEqual(contractapi.next_contract_ref(c, on_date="2026-02-01"), "TEST-2025-2")
		# outside the active season: calendar year, and the January contract is not in it before January
		self.assertEqual(contractapi.next_contract_ref(c, on_date="2025-06-01"), "TEST-2025-1")


def _truck(so_name, kg):
	"""A submitted truck taking kg from the order's first lot, loaded with load_truck as the current user."""
	row = frappe.db.get_value("Sales Order Item", {"parent": so_name}, ["name", "item_code"], as_dict=True)
	user = frappe.session.user
	frappe.set_user("Administrator")
	outturn_room(estate_outturn(), row.item_code, kg)
	frappe.set_user(user)
	contract = frappe.db.get_value("Sales Order", so_name, "custom_coffee_contract")
	bag = contractapi._bag_kg()
	dn = frappe.get_doc("Delivery Note", contractapi.load_truck(contract,
		[{"so_detail": row.name, "bags": int(kg // bag), "pockets": kg % bag}], "1", "V", "D", "X"))
	dn.submit()
	return dn


class TestContractStatus(IntegrationTestCase):
	def setUp(self):
		frappe.db.savepoint("contract_test")
		after_migrate()

	def tearDown(self):
		frappe.set_user("Administrator")
		try:
			frappe.db.rollback(save_point="contract_test")
		except Exception:
			frappe.db.rollback()

	def _allocated(self, kg=200, lot_kg=300):
		b = make_lot(estate_outturn(), GRADE, lot_kg)
		c = buyer()
		frappe.set_user(harvest_manager())
		so = contractapi.allocate(c, "TEST-1", {GRADE: 4.5}, [{"batch": b, "kg": kg}])
		return b, c, so, frappe.db.get_value("Sales Order Item", {"parent": so}, "name")

	def test_status_after_allocate(self):
		b, c, so, row = self._allocated()
		st = contractapi.contract_status("TEST-1")
		self.assertEqual([(l["held_kg"], l["dispatched_kg"], l["released_kg"], l["left_kg"]) for l in st["lots"]], [(200, 0, 0, 200)])
		self.assertEqual((st["customer"], st["orders"], st["done"]), (c, [so], False))
		self.assertEqual(st["lots"][0]["batch"], b)
		self.assertEqual(st["grades"], [{"grade": "Coffee Grade AA", "rate": 4.5, "kg": 200, "value": 900}])

	def test_release_part_frees_it(self):
		b, c, so, row = self._allocated()
		st = contractapi.release_lot(row, 50)
		lot = next(l for l in contractapi.estate_lots() if l["batch"] == b)
		self.assertEqual((lot["held_kg"], lot["free_kg"]), (150, 150))
		self.assertEqual((st["lots"][0]["released_kg"], st["lots"][0]["left_kg"], st["done"]), (50, 150, False))
		self.assertEqual(contractapi.contract_status("TEST-1")["lots"][0]["left_kg"], 150)
		self.assertNotEqual(frappe.db.get_value("Sales Order", so, "status"), "Closed")

	def test_release_more_than_left_refused(self):
		b, c, so, row = self._allocated()
		with self.assertRaises(frappe.ValidationError):
			contractapi.release_lot(row, 250)

	def test_release_after_partial_truck(self):
		from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice

		b, c, so, row = self._allocated()
		dn = _truck(so, 120)
		st = contractapi.release_lot(row)
		lot = st["lots"][0]
		self.assertEqual((lot["dispatched_kg"], lot["released_kg"], lot["left_kg"]), (120, 80, 0))
		self.assertTrue(st["done"])
		# delivered kg are not invoiced yet: the order stays open so the truck can still be invoiced
		self.assertNotEqual(frappe.db.get_value("Sales Order", so, "status"), "Closed")
		free = next(l for l in contractapi.estate_lots() if l["batch"] == b)
		self.assertEqual(free["held_kg"], 0)
		frappe.set_user("Administrator")
		si = make_sales_invoice(dn.name)
		si.insert(ignore_permissions=True)  # validate runs the Closed-order check

	def test_close_done_orders_after_truck_invoiced(self):
		from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice

		b, c, so, row = self._allocated()
		dn = _truck(so, 120)
		contractapi.release_lot(row)
		self.assertNotEqual(frappe.db.get_value("Sales Order", so, "status"), "Closed")
		# nothing billed yet: nothing to close
		self.assertEqual(contractapi.close_done_orders("TEST-1"), [])
		frappe.set_user("Administrator")
		si = make_sales_invoice(dn.name)
		si.insert(ignore_permissions=True)
		si.submit()
		frappe.set_user(harvest_manager())
		self.assertEqual(contractapi.close_done_orders("TEST-1"), [so])
		self.assertEqual(frappe.db.get_value("Sales Order", so, "status"), "Closed")
		self.assertEqual(contractapi.close_done_orders("TEST-1"), [])  # already closed

	def test_close_done_orders_leaves_open_lots(self):
		b, c, so, row = self._allocated()
		self.assertEqual(contractapi.close_done_orders("TEST-1"), [])
		self.assertNotEqual(frappe.db.get_value("Sales Order", so, "status"), "Closed")

	def test_release_all_without_deliveries_closes_order(self):
		b, c, so, row = self._allocated()
		st = contractapi.release_lot(row)
		self.assertTrue(st["done"])
		self.assertEqual(frappe.db.get_value("Sales Order", so, "status"), "Closed")

	def test_held_lot_blocks_outturn_cancel_with_contract_name(self):
		b, c, so, row = self._allocated()
		msg = contractapi.held_lots_message([b])
		self.assertIn("TEST-1", msg)
		self.assertIn(c, msg)
		self.assertIn(so, msg)
		self.assertIsNone(contractapi.held_lots_message([]))

	def test_free_lot_has_no_message(self):
		b = make_lot(estate_outturn(), GRADE, 300)
		self.assertIsNone(contractapi.held_lots_message([b]))

	def test_outturn_cancel_blocked_when_lot_held(self):
		b, c, so, row = self._allocated()
		frappe.set_user("Administrator")
		doc = frappe.get_doc("Outturn Statement", estate_outturn())
		with self.assertRaisesRegex(frappe.ValidationError, "TEST-1"):
			doc.cancel()  # through the real before_cancel hook
		self.assertEqual(frappe.db.get_value("Outturn Statement", doc.name, "docstatus"), 1)

	def test_stock_reset_blocked_when_lot_held(self):
		from upande_coffee import stock_reset

		b, c, so, row = self._allocated()
		frappe.set_user("Administrator")  # the reset is an admin script
		line = {"item": GRADE, "warehouse": estate_store(), "batch": b, "system": 300, "count": 100}
		with self.assertRaisesRegex(frappe.ValidationError, "TEST-1"):
			stock_reset._post([line], frappe.db.get_value("Warehouse", estate_store(), "company"), today(), "23:59:00", "t")


GRADE_2 = "Coffee Grade AB"


def outturn_room(outturn, item_code, kg):
	"""Make the outturn's grade row hold kg more than is already dispatched (the bench's estate outturn is
	fully dispatched), so the existing over-dispatch guard lets a test truck through. Rolled back per test."""
	from upande_coffee.selling_hooks import get_dispatched_qty

	want = get_dispatched_qty("Delivery Note", outturn, item_code) + kg
	row = frappe.db.get_value("Outturn Details", {"parent": outturn, "parenttype": "Outturn Statement",
		"item_code": item_code}, "name")
	if row:
		frappe.db.set_value("Outturn Details", row, "net_weight", want, update_modified=False)
	else:
		frappe.get_doc({"doctype": "Outturn Details", "parent": outturn, "parenttype": "Outturn Statement",
			"parentfield": "table_cyvh", "grade": item_code, "item_code": item_code, "net_weight": want,
			"idx": 99}).db_insert()


class TestTruck(IntegrationTestCase):
	def setUp(self):
		frappe.db.savepoint("contract_test")
		after_migrate()

	def tearDown(self):
		frappe.set_user("Administrator")
		try:
			frappe.db.rollback(save_point="contract_test")
		except Exception:
			frappe.db.rollback()

	def _round(self, customer, item_code, kg, contract="TEST-1", price=4.5, outturn=None, lot_kg=None):
		"""One allocation round of kg of one lot (lot_kg in store, default kg), as the harvest manager.
		Returns (batch, so, so_detail)."""
		o = outturn or estate_outturn()
		outturn_room(o, item_code, lot_kg or kg)
		b = make_lot(o, item_code, lot_kg or kg)
		frappe.set_user(harvest_manager())
		so = contractapi.allocate(customer, contract, {item_code: price}, [{"batch": b, "kg": kg}])
		frappe.set_user("Administrator")
		return b, so, frappe.db.get_value("Sales Order Item", {"parent": so}, "name")

	def _load(self, lines, **kw):
		frappe.set_user(harvest_manager())
		name = contractapi.load_truck(kw.get("contract", "TEST-1"), lines, "8196", "KDB 196Z", "Justus Mutai", "NKG Ruiru")
		return frappe.get_doc("Delivery Note", name)

	def test_truck_from_two_rounds_carries_outturns(self):
		c = buyer()
		b1, so1, r1 = self._round(c, GRADE, 200)
		b2, so2, r2 = self._round(c, GRADE_2, 100, price=4)
		self.assertNotEqual(so1, so2)
		o = estate_outturn()
		dn = self._load([{"so_detail": r1, "bags": 3, "pockets": 0}, {"so_detail": r2, "bags": 1, "pockets": 40}])
		self.assertEqual(dn.docstatus, 0)
		self.assertEqual(sorted((i.custom_outturn_number, i.batch_no, i.qty) for i in dn.items),
			sorted([(o, b1, 180), (o, b2, 100)]))
		self.assertEqual(sorted((i.so_detail, i.against_sales_order) for i in dn.items), sorted([(r1, so1), (r2, so2)]))
		self.assertEqual(sorted((i.custom_no_of_bags, i.custom_no_of_pockets) for i in dn.items), [(1, 40), (3, 0)])
		self.assertEqual((dn.custom_dispatch_permit, dn.vehicle_no, dn.driver_name, dn.custom_dispatch_destination),
			("8196", "KDB 196Z", "Justus Mutai", "NKG Ruiru"))
		self.assertFalse(dn.get("custom_outturn_number"))
		dn.submit()  # as the harvest manager
		st = contractapi.contract_status("TEST-1")
		self.assertEqual(sorted(l["left_kg"] for l in st["lots"]), [0, 20])
		self.assertEqual(contractapi.row_lot(r1)["held_kg"], 20)

	def test_dispatch_note_prints_lines_and_totals(self):
		c = buyer()
		b1, so1, r1 = self._round(c, GRADE, 200)
		b2, so2, r2 = self._round(c, GRADE_2, 100, price=4)
		o = estate_outturn()
		dn = self._load([{"so_detail": r1, "bags": 3, "pockets": 0}, {"so_detail": r2, "bags": 1, "pockets": 40}])
		html = frappe.get_print("Delivery Note", dn.name, print_format="Coffee Dispatch Note")
		for s in (o, "8196", "NKG Ruiru", "KDB 196Z", "Justus Mutai", "280", "180", "100", "COFFEE DISPATCH NOTE"):
			self.assertIn(s, html)
		# the frame's own "Get PDF" link carries letterhead=None, so check the format's own part
		body = html[html.index('class="cdn"'):]
		self.assertNotIn("None", body)
		# live grade names are full item names ("Coffee Grade AA"): the note prints the short code
		self.assertIn(f"<td>{o}</td><td>AA</td>", body)
		self.assertIn(f"<td>{o}</td><td>AB</td>", body)
		self.assertNotIn("Coffee Grade AA", body)
		self.assertIn("This is an official dispatch document", body)

	def test_dispatch_note_escapes_entered_values(self):
		b, so, r = self._round(buyer(), GRADE, 100)
		dn = self._load([{"so_detail": r, "bags": 1, "pockets": 0}])
		frappe.db.set_value("Delivery Note", dn.name, {"driver_name": "<b>X</b>", "custom_dispatch_destination": "<img src=x onerror=alert(1)>"})
		body = frappe.get_print("Delivery Note", dn.name, print_format="Coffee Dispatch Note")
		body = body[body.index('class="cdn"'):]
		self.assertIn("&lt;b&gt;X&lt;/b&gt;", body)
		self.assertNotIn("<b>X</b>", body)
		self.assertNotIn("<img src=x", body)

	def test_truck_same_grade_from_two_rounds_submits(self):
		# ERPNext's reserved-batch check compares a row with every reservation of the same item in the note;
		# the other round's lot is another batch, so it is no conflict (each lot leaves whole: qty >= its stock)
		c = buyer()
		b1, so1, r1 = self._round(c, GRADE, 60)
		b2, so2, r2 = self._round(c, GRADE, 60, outturn=second_estate_outturn())
		self.assertNotEqual(b1, b2)
		dn = self._load([{"so_detail": r1, "bags": 1, "pockets": 0}, {"so_detail": r2, "bags": 1, "pockets": 0}])
		dn.submit()
		self.assertEqual(sorted(l["left_kg"] for l in contractapi.contract_status("TEST-1")["lots"]), [0, 0])

	def _shared_lot(self):
		"""A 120 kg lot held 80 kg by contract TEST-1 (A) and 40 kg by TEST-2 (B). Returns (batch, A row, B order)."""
		c = buyer()
		b, so_a, r_a = self._round(c, GRADE, 80, lot_kg=120)
		frappe.set_user(harvest_manager())
		so_b = contractapi.allocate(c, "TEST-2", {GRADE: 4.5}, [{"batch": b, "kg": 40}])
		frappe.set_user("Administrator")
		return b, r_a, so_b

	def test_shared_lot_truck_taking_own_share_submits(self):
		# A takes its 80 kg and leaves 40 kg, exactly what B holds: fair, so it submits (ERPNext's own check
		# refuses it, as 80 >= the 40 left)
		b, r_a, so_b = self._shared_lot()
		dn = self._load([{"so_detail": r_a, "bags": 1, "pockets": 20}])
		dn.submit()
		self.assertEqual(contractapi.row_lot(r_a)["held_kg"], 0)
		lot = next(l for l in contractapi.estate_lots() if l["batch"] == b)
		self.assertEqual((lot["in_store_kg"], lot["held_kg"], lot["free_kg"]), (40, 40, 0))
		self.assertEqual([(h["sales_order"], h["kg"]) for h in lot["held_for"]], [(so_b, 40)])

	def test_truck_leaving_less_than_other_hold_refused(self):
		# load_truck and validate_contract_truck never let A take more than its own 80 kg, so the batch cannot
		# drop below B's 40 through a truck; the check is driven on A's submitted truck with the batch stock read
		# as 30 kg (as if 10 kg of B's coffee had left on it)
		from unittest.mock import patch

		from erpnext.stock.doctype.batch import batch as batch_module

		b, r_a, so_b = self._shared_lot()
		dn = self._load([{"so_detail": r_a, "bags": 1, "pockets": 20}])
		dn.submit()
		with patch.object(batch_module, "get_batch_qty", return_value=30):
			with self.assertRaisesRegex(frappe.ValidationError, f"{b}.*{so_b}.*40"):
				dn.validate_reserved_batches()
		with patch.object(batch_module, "get_batch_qty", return_value=40):
			dn.validate_reserved_batches()  # exactly B's hold left: fine

	def test_cancel_truck_on_over_held_lot(self):
		# cancelling a truck puts coffee back: the fair check must not refuse it, even when the lot is already
		# short of what the other contract holds (stock read as 30 kg, B holds 40)
		from unittest.mock import patch

		from erpnext.stock.doctype.batch import batch as batch_module

		b, r_a, so_b = self._shared_lot()
		dn = self._load([{"so_detail": r_a, "bags": 1, "pockets": 20}])
		dn.submit()
		frappe.set_user("Administrator")
		with patch.object(batch_module, "get_batch_qty", return_value=30):
			dn.cancel()
		self.assertEqual(frappe.db.get_value("Delivery Note", dn.name, "docstatus"), 2)
		self.assertEqual(contractapi.row_lot(r_a)["held_kg"], 80)

	def test_note_without_outturns_uses_erpnext_check(self):
		from unittest.mock import patch

		from erpnext.stock.doctype.delivery_note.delivery_note import DeliveryNote

		from upande_coffee.overrides.delivery_note import CoffeeDeliveryNote

		dn = frappe.new_doc("Delivery Note")
		self.assertIsInstance(dn, CoffeeDeliveryNote)  # the hook extends the class
		dn.append("items", {"item_code": GRADE, "qty": 1})
		with patch.object(DeliveryNote, "validate_reserved_batches", autospec=True) as erpnext_check:
			dn.validate_reserved_batches()
		erpnext_check.assert_called_once_with(dn)

	def test_truck_over_held_refused(self):
		b, so, r = self._round(buyer(), GRADE, 100)
		frappe.set_user(harvest_manager())
		n = frappe.db.count("Delivery Note")
		with self.assertRaisesRegex(frappe.ValidationError, b):
			contractapi.load_truck("TEST-1", [{"so_detail": r, "bags": 2, "pockets": 0}], "1", "V", "D", "X")
		with self.assertRaisesRegex(frappe.ValidationError, "pocket"):
			contractapi.load_truck("TEST-1", [{"so_detail": r, "bags": 0, "pockets": 60}], "1", "V", "D", "X")
		with self.assertRaisesRegex(frappe.ValidationError, b):
			contractapi.load_truck("TEST-1", [{"so_detail": r, "bags": 0, "pockets": 0}], "1", "V", "D", "X")
		self.assertEqual(frappe.db.count("Delivery Note"), n)

	def _stock_settings_cache_matches_db(self):
		# runs after tearDown's savepoint rollback, which fires no after_rollback hook: drop the cached
		# Stock Settings the test re-cached with batch fields off, so other tests and sessions read the DB again
		frappe.clear_document_cache("Stock Settings", "Stock Settings")
		db = frappe.db.sql("select value from tabSingles where doctype = 'Stock Settings' and field = 'use_serial_batch_fields'")
		self.assertEqual(frappe.get_single_value("Stock Settings", "use_serial_batch_fields"), int((db or [[0]])[0][0] or 0))

	def test_truck_with_batch_fields_off(self):
		# ERPNext then maps each reserved row with a saved bundle of the whole reservation: the truck takes
		# less, so it must carry the batch on the row instead and leave no orphan bundle behind
		self.addCleanup(self._stock_settings_cache_matches_db)
		frappe.db.set_single_value("Stock Settings", "use_serial_batch_fields", 0)
		frappe.clear_document_cache("Stock Settings", "Stock Settings")
		b, so, r = self._round(buyer(), GRADE, 200)
		bundles = frappe.db.count("Serial and Batch Bundle", {"docstatus": 0})
		dn = self._load([{"so_detail": r, "bags": 2, "pockets": 5}])
		self.assertEqual([(i.batch_no, i.qty, i.use_serial_batch_fields) for i in dn.items], [(b, 125, 1)])
		self.assertEqual(frappe.db.count("Serial and Batch Bundle", {"docstatus": 0}), bundles)
		dn.submit()
		self.assertEqual(contractapi.row_lot(r)["held_kg"], 75)

	def test_desk_note_from_contract_order_refused(self):
		# Create > Delivery Note on a contract order: rows without their lot's outturn are refused
		from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note

		b, so, r = self._round(buyer(), GRADE, 200)
		frappe.set_user(harvest_manager())
		dn = make_delivery_note(so, kwargs={"for_reserved_stock": 1})
		self.assertEqual(dn.get("business_unit"), "Endebess Coffee")  # the in-memory gate holds for mapped notes
		self.assertFalse([i for i in dn.items if i.get("custom_outturn_number")])
		with self.assertRaisesRegex(frappe.ValidationError, "TEST-1.*Load truck"):
			dn.insert()

	def test_booking_note_unaffected(self):
		# an Endebess note against a booking (not a contract order) passes the guard untouched
		booking = draft_order(buyer(), "Endebess Coffee", GRADE, 10, 5, custom_harvest_date=today())
		frappe.set_user(harvest_manager())
		dn = frappe.new_doc("Delivery Note")
		dn.update({"customer": buyer(), "business_unit": "Endebess Coffee", "posting_date": today()})
		dn.append("items", {"item_code": GRADE, "qty": 5, "rate": 1, "warehouse": estate_store(),
			"against_sales_order": booking.name, "so_detail": booking.items[0].name})
		before = dn.as_dict()
		contractapi.validate_contract_truck(dn)
		self.assertEqual(dn.as_dict(), before)

	def test_truck_other_contract_refused(self):
		b, so, r = self._round(buyer(), GRADE, 100)
		frappe.set_user(harvest_manager())
		with self.assertRaisesRegex(frappe.ValidationError, "TEST-2"):
			contractapi.load_truck("TEST-2", [{"so_detail": r, "bags": 1, "pockets": 0}], "1", "V", "D", "X")

	def test_second_draft_truck_for_same_lot_refused(self):
		b, so, r = self._round(buyer(), GRADE, 200)
		dn = self._load([{"so_detail": r, "bags": 1, "pockets": 0}])
		with self.assertRaisesRegex(frappe.ValidationError, dn.name):
			contractapi.load_truck("TEST-1", [{"so_detail": r, "bags": 1, "pockets": 0}], "1", "V", "D", "X")

	def test_truck_in_contract_currency(self):
		was = frappe.db.get_default("currency")
		frappe.db.set_default("currency", "KES")
		try:
			b, so, r = self._round(buyer("USD"), GRADE, 100)
			dn = self._load([{"so_detail": r, "bags": 1, "pockets": 0}])
			self.assertEqual(dn.currency, "USD")
			self.assertEqual(dn.currency, frappe.db.get_value("Sales Order", so, "currency"))
		finally:
			frappe.set_user("Administrator")
			frappe.db.set_default("currency", was)
			frappe.defaults._clear_cache("__default")

	def test_hand_edited_batch_refused(self):
		b, so, r = self._round(buyer(), GRADE, 200)
		other = make_lot("TESTX-1", GRADE, 300)  # another lot of the same grade
		dn = self._load([{"so_detail": r, "bags": 3, "pockets": 0}])
		dn.items[0].batch_no = other
		with self.assertRaisesRegex(frappe.ValidationError, b):
			dn.save()

	def test_hand_edited_qty_over_held_refused(self):
		b, so, r = self._round(buyer(), GRADE, 100)
		outturn_room(estate_outturn(), GRADE, 500)
		dn = self._load([{"so_detail": r, "bags": 1, "pockets": 0}])
		dn.items[0].custom_no_of_bags = 2  # 120 kg, only 100 held
		with self.assertRaisesRegex(frappe.ValidationError, b):
			dn.save()

	def test_roses_note_skips_contract_check(self):
		from unittest.mock import patch

		dn = frappe.new_doc("Delivery Note")
		dn.update({"customer": buyer(), "company": frappe.db.get_value("Warehouse", estate_store(), "company"),
			"posting_date": today(), "business_unit": "Roses"})
		dn.append("items", {"item_code": GRADE, "qty": 5, "rate": 1, "warehouse": estate_store(),
			"against_sales_order": "SAL-ORD-NOT-COFFEE"})
		calls = []
		real_sql = frappe.db.sql
		with patch.object(contractapi, "row_lot", side_effect=AssertionError("row_lot read for a non-coffee note")), \
				patch.object(frappe.db, "sql", side_effect=lambda *a, **k: calls.append(a) or real_sql(*a, **k)):
			contractapi.validate_contract_truck(dn)
		self.assertEqual(calls, [])
		dn.items[0].against_sales_order = None
		dn.flags.ignore_mandatory = True
		with patch.object(contractapi, "row_lot", side_effect=AssertionError("row_lot read for a non-coffee note")):
			dn.insert()  # through the real hooks
		self.assertTrue(dn.name)

	def test_weighbridge_and_report_see_truck(self):
		from upande_coffee.upande_coffee.report.coffee_dispatch_summary import coffee_dispatch_summary
		from upande_coffee.weighbridge.setup import ensure_load_types
		from upande_coffee.weighbridge.test_weighbridge_allocation import DISPATCH, PREFIX, alloc, push_ticket

		c = buyer()
		b, so, r = self._round(c, GRADE, 200)
		dn = self._load([{"so_detail": r, "bags": 3, "pockets": 0}])
		dn.submit()
		frappe.set_user("Administrator")
		ensure_load_types()
		settings = frappe.get_doc("Sensor Settings")
		if not any(s.ticket_prefix == PREFIX for s in settings.scales):
			settings.append("scales", {"ticket_prefix": PREFIX, "title": "Coffee Test Bridge", "crops": "Coffee",
				"active": 1, "device_user": "Administrator"})
			settings.save(ignore_permissions=True)
		t = push_ticket(DISPATCH, 5000, 5180, party_name=c)
		alloc(t, [], delivery_note=dn.name).submit()
		self.assertEqual(frappe.db.get_value("Delivery Note", dn.name, "weighbridge_ticket"), t)
		rows = coffee_dispatch_summary.execute({"from_date": today(), "to_date": today()})[1]
		self.assertTrue(any(x["delivery_note"] == dn.name and x["source"] == "Endebess" for x in rows))


class TestHeldLotGuard(IntegrationTestCase):
	"""Any stock document taking a held lot's kg out of the estate store (desk Stock Entry, Stock Reconciliation,
	Delivery Note, Sales Invoice with stock) is refused when it would leave less than other orders hold."""

	def setUp(self):
		frappe.db.savepoint("contract_test")
		after_migrate()

	def tearDown(self):
		frappe.set_user("Administrator")
		try:
			frappe.db.rollback(save_point="contract_test")
		except Exception:
			frappe.db.rollback()

	def _held(self):
		"""A 300 kg lot, 200 kg held on TEST-1; plus a free lot of the same grade, so ERPNext's per-item
		reserved check (item + warehouse, not batch) never refuses first. Returns (batch, buyer, order)."""
		make_lot(second_estate_outturn(), GRADE, 500)
		b = make_lot(estate_outturn(), GRADE, 300); c = buyer()
		so = contractapi.allocate(c, "TEST-1", {GRADE: 4.5}, [{"batch": b, "kg": 200}])
		return b, c, so

	def _issue(self, batch, kg):
		store = estate_store()
		se = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Issue",
			"company": frappe.db.get_value("Warehouse", store, "company"), "posting_date": today(), "from_warehouse": store,
			"items": [{"item_code": GRADE, "s_warehouse": store, "qty": kg, "use_serial_batch_fields": 1, "batch_no": batch}]})
		se.insert()
		se.submit()
		return se

	def _lot(self, b):
		return next(l for l in contractapi.estate_lots() if l["batch"] == b)

	def test_material_issue_into_held_lot_refused(self):
		b, c, so = self._held()
		frappe.db.savepoint("issue")
		with self.assertRaisesRegex(frappe.ValidationError, b) as refused:
			self._issue(b, 150)
		frappe.db.rollback(save_point="issue")
		self.assertIn(c, str(refused.exception))
		self.assertIn("TEST-1", str(refused.exception))
		lot = self._lot(b)
		self.assertEqual((lot["in_store_kg"], lot["held_kg"], lot["free_kg"]), (300, 200, 100))

	def test_material_issue_of_free_kg_passes(self):
		b, c, so = self._held()
		self._issue(b, 100)
		lot = self._lot(b)
		self.assertEqual((lot["in_store_kg"], lot["held_kg"], lot["free_kg"]), (200, 200, 0))

	def test_stock_reconciliation_below_holds_refused(self):
		b, c, so = self._held()
		store = estate_store()
		sr = frappe.get_doc({"doctype": "Stock Reconciliation", "purpose": "Stock Reconciliation",
			"company": frappe.db.get_value("Warehouse", store, "company"), "posting_date": today(),
			"items": [{"item_code": GRADE, "warehouse": store, "qty": 100, "valuation_rate": 1,
				"use_serial_batch_fields": 1, "batch_no": b}]})
		sr.insert()
		frappe.db.savepoint("recon")
		with self.assertRaisesRegex(frappe.ValidationError, "TEST-1") as refused:
			sr.submit()
		frappe.db.rollback(save_point="recon")
		self.assertIn(c, str(refused.exception))
		self.assertEqual(self._lot(b)["in_store_kg"], 300)

	def test_stock_reconciliation_counting_up_not_ours_to_refuse(self):
		# a count above the holds is not refused by the coffee guard (ERPNext's own validate still refuses any recount
		# of an item + warehouse with reservations: that is ERPNext's rule, unchanged)
		b, c, so = self._held()
		sr = frappe.new_doc("Stock Reconciliation")
		sr._action = "submit"
		sr.append("items", {"item_code": GRADE, "warehouse": estate_store(), "qty": 250, "batch_no": b, "idx": 1})
		contractapi.guard_held_lots_count(sr)

	def test_desk_note_without_order_into_held_lot_refused(self):
		b, c, so = self._held()
		store = estate_store()
		dn = frappe.get_doc({"doctype": "Delivery Note", "customer": buyer("KES"), "posting_date": today(),
			"company": frappe.db.get_value("Warehouse", store, "company"),
			"items": [{"item_code": GRADE, "qty": 150, "rate": 1, "warehouse": store, "use_serial_batch_fields": 1,
				"batch_no": b}]})
		dn.insert()
		frappe.db.savepoint("dn")
		with self.assertRaisesRegex(frappe.ValidationError, "TEST-1"):
			dn.submit()
		frappe.db.rollback(save_point="dn")

	def test_roses_stock_documents_run_no_sql(self):
		from unittest.mock import patch

		contractapi._store()  # the cached settings, as on a warm server
		other = frappe.db.get_value("Warehouse", {"name": ["!=", estate_store()], "is_group": 0}, "name")
		docs = []
		se = frappe.new_doc("Stock Entry")
		se.update({"stock_entry_type": "Material Issue", "docstatus": 1})
		se.append("items", {"item_code": "ROSE", "s_warehouse": other, "qty": 5, "batch_no": "ROSE-BATCH"})
		se.append("items", {"item_code": "ROSE", "t_warehouse": estate_store(), "qty": 5, "batch_no": "ROSE-BATCH"})
		se.append("items", {"item_code": "ROSE", "s_warehouse": estate_store(), "qty": 5})  # no batch
		docs.append(se)
		dn = frappe.new_doc("Delivery Note")
		dn.update({"docstatus": 1, "business_unit": "Roses"})
		dn.append("items", {"item_code": "ROSE", "warehouse": other, "qty": 5, "batch_no": "ROSE-BATCH",
			"against_sales_order": "SAL-ORD-ROSES"})
		docs.append(dn)
		si = frappe.new_doc("Sales Invoice")
		si.update({"docstatus": 1, "update_stock": 0})
		si.append("items", {"item_code": "ROSE", "warehouse": estate_store(), "qty": 5, "batch_no": "ROSE-BATCH"})
		docs.append(si)
		sr = frappe.new_doc("Stock Reconciliation")
		sr._action = "submit"
		sr.append("items", {"item_code": "ROSE", "warehouse": estate_store(), "qty": 9, "current_qty": 5,
			"batch_no": "ROSE-BATCH"})  # counted up: nothing leaves
		sr.append("items", {"item_code": "ROSE", "warehouse": other, "qty": 1, "current_qty": 5, "batch_no": "ROSE-BATCH"})
		sr.append("items", {"item_code": "ROSE", "warehouse": estate_store(), "qty": 1, "current_qty": 5})  # no batch
		calls = []
		real_sql = frappe.db.sql
		with patch.object(frappe.db, "sql", side_effect=lambda *a, **k: calls.append(a) or real_sql(*a, **k)):
			for d in docs:
				contractapi.guard_held_lots(d)
			contractapi.guard_held_lots_count(sr)
		self.assertEqual(calls, [])

	def test_guard_registered_on_stock_doctypes(self):
		from frappe import get_hooks

		events = get_hooks("doc_events")
		for dt, event, fn in [("Stock Entry", "on_submit", "guard_held_lots"), ("Delivery Note", "on_submit", "guard_held_lots"),
				("Sales Invoice", "on_submit", "guard_held_lots"), ("Stock Reconciliation", "before_validate", "guard_held_lots_count")]:
			hooks = events.get(dt, {}).get(event) or []
			self.assertIn(f"upande_coffee.api.contractapi.{fn}", hooks if isinstance(hooks, list) else [hooks], dt)
