# Copyright (c) 2026, Upande and contributors
"""Coffee dispatch approval: Mill Manager → General Manager → Director before the truck leaves."""

import json

import frappe
from frappe.tests import IntegrationTestCase

from upande_coffee import dispatch_approval as ap
from upande_coffee.api import dispatchapi

MAKER, MILL, GM, DIR, BOTH = ("dxa-maker@example.com", "dxa-mill@example.com", "dxa-gm@example.com",
	"dxa-director@example.com", "dxa-gm-dir@example.com")
ROLES = {MAKER: ["Coffee Harvest Manager", "Stock User", "Sales User"], MILL: ["Mill Manager"], GM: ["General Manager Kaitet"],
	DIR: ["Executive Director Kaitet"], BOTH: ["General Manager Kaitet", "Executive Director Kaitet"]}


def _user(email):
	if not frappe.db.exists("User", email):
		frappe.get_doc({"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0,
			"roles": [{"role": r} for r in ROLES[email]]}).insert(ignore_permissions=True)


def as_user(user, fn, *a):
	frappe.set_user(user)
	try:
		return fn(*a)
	finally:
		frappe.set_user("Administrator")


def queued_to(name):
	return set(frappe.db.sql_list("""select r.recipient from `tabEmail Queue Recipient` r join `tabEmail Queue` q on q.name = r.parent
		where q.reference_doctype = 'Delivery Note' and q.reference_name = %s""", name))


class TestDispatchApproval(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		for r in ("Mill Manager", "General Manager Kaitet", "Executive Director Kaitet"):
			if not frappe.db.exists("Role", r):
				frappe.get_doc({"doctype": "Role", "role_name": r, "desk_access": 1}).insert(ignore_permissions=True)
		for u in ROLES:
			_user(u)
		# only the test users hold the approval roles here, so emails and "nobody else" checks are exact
		frappe.db.delete("Has Role", {"role": ["in", ["Mill Manager", "General Manager Kaitet", "Executive Director Kaitet"]],
			"parent": ["not like", "dxa-%"], "parenttype": "User"})
		frappe.db.set_single_value("Coffee Settings", {"dispatch_approval_required": 1, "approval_role_mill": "Mill Manager",
			"approval_role_gm": "General Manager Kaitet", "approval_role_director": "Executive Director Kaitet"})
		frappe.clear_cache(user=MAKER)
		self.name = self.make_note()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def make_note(self):
		opts = dispatchapi.editor_options()
		o = next(x for x in opts["outturns"] if not x.get("estate") and x["grades"])
		g = o["grades"][0]
		receiver = frappe.db.get_value("Customer", {"disabled": 0, "is_internal_customer": 0}, "name")
		head = {"customer": receiver, "posting_date": frappe.utils.nowdate(), "vehicle_no": "KDA 100A", "driver_name": "Test Driver"}
		r = as_user(MAKER, dispatchapi.save_note, json.dumps({"header": head,
			"rows": [{"outturn": o["outturn"], "item_code": g.item_code, "bags": 1, "pockets": 0}]}))
		return r["name"]

	def doc(self):
		return frappe.get_doc("Delivery Note", self.name)

	def submit(self, user=MAKER):
		return as_user(user, lambda: self.doc().submit())

	def test_gate_blocks_until_all_three_approve_in_order(self):
		self.assertRaisesRegex(frappe.ValidationError, "needs approval", self.submit)
		as_user(MAKER, dispatchapi.request_approval, self.name)
		self.assertEqual(self.doc().custom_dispatch_approval, "Pending Mill Manager")
		self.assertEqual(queued_to(self.name), {MILL})
		# out of order: the GM can't approve the Mill Manager's step
		self.assertRaisesRegex(frappe.ValidationError, "waits for the Mill Manager", as_user, GM, dispatchapi.approve_note, self.name)
		as_user(MILL, dispatchapi.approve_note, self.name)
		self.assertEqual(self.doc().custom_dispatch_approval, "Pending General Manager")
		self.assertRaisesRegex(frappe.ValidationError, "needs approval", self.submit)
		as_user(GM, dispatchapi.approve_note, self.name)
		self.assertEqual(self.doc().custom_dispatch_approval, "Pending Director")
		info = as_user(DIR, dispatchapi.approve_note, self.name)
		self.assertEqual(info["state"], "Approved")
		self.assertEqual([t["action"] for t in info["trail"]], ["Asked", "Approved", "Approved", "Approved"])
		self.assertIn(MAKER, queued_to(self.name))  # "approved: submit when the truck leaves"
		self.submit()
		self.assertEqual(self.doc().docstatus, 1)

	def test_mill_manager_maker_approves_own_step_when_asking(self):
		frappe.get_doc("User", MAKER).add_roles("Mill Manager")
		info = as_user(MAKER, dispatchapi.request_approval, self.name)
		self.assertEqual(info["state"], "Pending General Manager")
		self.assertEqual([(t["step"], t["action"], t["user"]) for t in info["round"]],
			[("Asked", "Asked", MAKER), ("Mill Manager", "Approved", MAKER)])
		self.assertEqual(queued_to(self.name), {GM, BOTH})  # the GMs, not the other Mill Manager
		self.assertRaisesRegex(frappe.ValidationError, "waits for the General Manager", as_user, MILL, dispatchapi.approve_note, self.name)
		as_user(BOTH, dispatchapi.approve_note, self.name)
		self.assertRaisesRegex(frappe.ValidationError, "already approved", as_user, BOTH, dispatchapi.approve_note, self.name)
		as_user(DIR, dispatchapi.approve_note, self.name)
		self.assertEqual(self.doc().custom_dispatch_approval, "Approved")

	def test_sole_mill_manager_can_ask_for_own_note(self):
		frappe.db.delete("Has Role", {"role": "Mill Manager", "parenttype": "User"})
		frappe.get_doc("User", MAKER).add_roles("Mill Manager")
		info = as_user(MAKER, dispatchapi.request_approval, self.name)
		self.assertEqual(info["state"], "Pending General Manager")

	def test_maker_cannot_approve_later_steps(self):
		frappe.get_doc("User", MAKER).add_roles("General Manager Kaitet")
		as_user(MAKER, dispatchapi.request_approval, self.name)
		as_user(MILL, dispatchapi.approve_note, self.name)
		self.assertRaisesRegex(frappe.ValidationError, "someone else approves", as_user, MAKER, dispatchapi.approve_note, self.name)

	def test_change_after_asking_sends_it_back_plain_save_does_not(self):
		as_user(MAKER, dispatchapi.request_approval, self.name)
		as_user(MILL, dispatchapi.approve_note, self.name)
		d = self.doc()
		d.remarks = "loading bay 2"
		as_user(MAKER, d.save)
		self.assertEqual(self.doc().custom_dispatch_approval, "Pending General Manager")
		d = self.doc()
		d.vehicle_no = "KDB 999Z"
		as_user(MAKER, d.save)
		d = self.doc()
		self.assertEqual(d.custom_dispatch_approval, "Sent Back")
		self.assertEqual(d.custom_dispatch_approvals[-1].action, "Changed")
		self.assertRaisesRegex(frappe.ValidationError, "needs approval", self.submit)
		# asking again restarts at the Mill Manager
		as_user(MAKER, dispatchapi.request_approval, self.name)
		self.assertEqual(self.doc().custom_dispatch_approval, "Pending Mill Manager")

	def test_send_back_needs_reason_and_goes_to_maker(self):
		as_user(MAKER, dispatchapi.request_approval, self.name)
		self.assertRaisesRegex(frappe.ValidationError, "Say why", as_user, MILL, dispatchapi.send_back_note, self.name, "")
		self.assertRaises(frappe.ValidationError, as_user, GM, dispatchapi.send_back_note, self.name, "not my step")
		frappe.db.delete("Email Queue", {"reference_name": self.name})
		as_user(MILL, dispatchapi.send_back_note, self.name, "Two bags short on the truck")
		d = self.doc()
		self.assertEqual(d.custom_dispatch_approval, "Sent Back")
		self.assertEqual(d.custom_dispatch_approvals[-1].note, "Two bags short on the truck")
		self.assertEqual(queued_to(self.name), {MAKER})

	def test_my_approvals_lists_only_what_i_can_approve_now(self):
		as_user(MAKER, dispatchapi.request_approval, self.name)
		self.assertIn(self.name, [r["name"] for r in as_user(MILL, dispatchapi.my_approvals)])
		self.assertNotIn(self.name, [r["name"] for r in as_user(GM, dispatchapi.my_approvals)])
		self.assertNotIn(self.name, [r["name"] for r in as_user(MAKER, dispatchapi.my_approvals)])

	def test_nobody_else_holds_a_role_refuses_to_ask(self):
		frappe.db.delete("Has Role", {"role": "Mill Manager", "parent": MILL})
		self.assertRaisesRegex(frappe.ValidationError, "Nobody else holds the Mill Manager", as_user, MAKER,
			dispatchapi.request_approval, self.name)

	def test_switched_off_changes_nothing(self):
		frappe.db.set_single_value("Coffee Settings", "dispatch_approval_required", 0)
		self.submit()
		self.assertEqual(self.doc().docstatus, 1)

	def test_device_and_disabled_accounts_never_approvers(self):
		self.assertNotIn("weighbridge@kaitet-group.upande.com", ap.approvers("Mill Manager"))
		frappe.db.set_value("User", GM, "enabled", 0)
		self.assertEqual(ap.approvers("General Manager Kaitet"), [BOTH])

	def test_fingerprint_ignores_batch(self):
		d = self.doc()
		fp = ap.fingerprint(d)
		d.items[0].batch_no = "ANY-BATCH"
		self.assertEqual(ap.fingerprint(d), fp)
		d.items[0].qty = d.items[0].qty + 1
		self.assertNotEqual(ap.fingerprint(d), fp)
