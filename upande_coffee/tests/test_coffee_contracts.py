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


def estate_outturn():
	"""First submitted estate Outturn Statement (the site's data decides; skip when there is none)."""
	from upande_coffee.ownership import outturn_owners

	for name in frappe.get_all("Outturn Statement", filters={"docstatus": 1}, pluck="name", order_by="creation asc"):
		if "estate" in outturn_owners(frappe.get_doc("Outturn Statement", name)):
			return name
	raise unittest_skip("no submitted estate Outturn Statement on this site")


def unittest_skip(reason):
	import unittest

	return unittest.SkipTest(reason)


def make_lot(outturn, item_code, kg):
	"""Batch {outturn}-{item_code}, with kg of it received into the estate clean store. Returns the batch name."""
	batch = f"{outturn}-{item_code}"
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
		self.assertEqual(names.index("custom_dispatch_permit"), names.index("weighbridge_ticket") + 1)
		self.assertEqual(names.index("custom_dispatch_destination"), names.index("custom_dispatch_permit") + 1)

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
