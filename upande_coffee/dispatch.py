# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Coffee dispatch notes: the truck that carries clean coffee out of the mill.

A coffee dispatch note is a Delivery Note with a stock row tied to an outturn
(custom_outturn_number): the grower's coffee going back to them, or estate coffee
going to a buyer. Charges notes (milling, handling, transport) have no stock rows
and are left alone, and so are returns and every other business unit's notes.

- Before submit: vehicle and driver are required (the permit is optional). A blank vehicle
  or driver is first filled from the weighbridge ticket the truck was weighed on.
- Form layout: Vehicle No and Driver Name sit on the main tab under the permit and
  destination, not in More Info → Transporter Info (ensure_truck_fields_up_front).
"""

import json

import frappe
from frappe import _

TRUCK_FIELDS = ("vehicle_no", "driver_name")
# Vehicle No and Driver Name go right after this field on the Delivery Note's main tab
TRUCK_AFTER = "customer_name"


def is_coffee_dispatch(doc):
	"""A stock row from an outturn makes the note a coffee dispatch (not a return)."""
	if doc.get("is_return"):
		return False
	codes = {r.item_code for r in doc.get("items") or [] if r.get("custom_outturn_number") and r.get("item_code")}
	return any(frappe.get_cached_value("Item", c, "is_stock_item") for c in codes)


def missing_truck_details(doc, meta=None):
	"""Labels of the truck details a coffee dispatch note still lacks (doc: a document or a dict of its values)."""
	meta = meta or doc.meta
	# the movement permit is optional: the mill submits without one (user, 2026-12-17)
	need = [("vehicle_no", _("Vehicle No")), ("driver_name", _("Driver Name"))]
	return [label for f, label in need if meta.has_field(f) and not (doc.get(f) or "").strip()]


def require_truck(doc, method=None):
	"""Delivery Note before_submit: no coffee leaves without its truck on the note."""
	if not is_coffee_dispatch(doc):
		return
	ticket = doc.get("weighbridge_ticket")
	if ticket and not all((doc.get(f) or "").strip() for f in TRUCK_FIELDS):
		t = frappe.db.get_value("Weighbridge Ticket", ticket, ["vehicle", "driver"], as_dict=True) or {}
		if not (doc.vehicle_no or "").strip() and t.get("vehicle"):
			doc.vehicle_no = t.vehicle
		if not (doc.driver_name or "").strip() and t.get("driver"):
			doc.driver_name = t.driver
	missing = missing_truck_details(doc)
	if missing:
		frappe.throw(_("Coffee leaves the mill on a truck: fill in {0} before submitting {1}.").format(
			", ".join(frappe.bold(m) for m in missing), doc.name), title=_("Truck details missing"))


def ensure_truck_fields_up_front():
	"""Move Vehicle No and Driver Name onto the Delivery Note's main tab, under the customer
	(the dispatch permit and destination custom fields sit there too). Kept in the doctype's
	field_order Property Setter, the one Customize Form writes; an existing order is edited
	in place, never rebuilt, so other moves made there survive."""
	meta = frappe.get_meta("Delivery Note")
	if not all(meta.has_field(f) for f in TRUCK_FIELDS + (TRUCK_AFTER,)):
		return
	name = frappe.db.get_value("Property Setter", {"doc_type": "Delivery Note", "property": "field_order",
		"doctype_or_field": "DocType"}, "name")
	if name:
		order = json.loads(frappe.db.get_value("Property Setter", name, "value") or "[]")
	else:
		order = [f.fieldname for f in frappe.get_meta("Delivery Note", cached=False).fields if not f.get("is_custom_field")]
	if TRUCK_AFTER not in order:
		return
	want = [f for f in order if f not in TRUCK_FIELDS]
	at = want.index(TRUCK_AFTER) + 1
	want[at:at] = list(TRUCK_FIELDS)
	if want == order:
		return
	if name:
		frappe.db.set_value("Property Setter", name, "value", json.dumps(want))
	else:
		frappe.make_property_setter({"doctype": "Delivery Note", "doctype_or_field": "DocType",
			"property": "field_order", "value": json.dumps(want), "property_type": "Data"}, validate_fields_for_doctype=False)
	frappe.clear_cache(doctype="Delivery Note")


# ── Email on submit ─────────────────────────────────────────────────────────
# A submitted coffee dispatch note goes by email to the people on Coffee Settings →
# Dispatch Emails, Endebess-branded, with the note's PDF attached.
DISPATCH_EMAIL_TEMPLATE = "upande_coffee/templates/emails/coffee_dispatch.html"
DISPATCH_PRINT_FORMAT = "Coffee Dispatch Note"
DISPATCH_LOGO = "/assets/upande_coffee/images/endebess_coffee_seeds_logo.png"
# the live stand-in that sent this email before the app did: while it is enabled the app stays quiet
HOTFIX_SCRIPT = "Coffee Dispatch email (hotfix)"


def dispatch_email_recipients():
	import re

	raw = frappe.db.get_single_value("Coffee Settings", "dispatch_email_recipients") or ""
	return [e for e in re.split(r"[\s,;]+", raw) if "@" in e]


def dispatch_email_context(doc):
	"""Rows, totals and labels the dispatch email shows for a coffee dispatch note."""
	from frappe.utils import flt, get_url

	outturns = list({r.custom_outturn_number for r in doc.items if r.get("custom_outturn_number")})
	booking = {}
	if outturns:
		for o in frappe.db.sql("""SELECT os.name, so.customer_name, c.is_internal_customer
			FROM `tabOutturn Statement` os
			LEFT JOIN `tabSales Order` so ON so.name = os.custom_source_sales_order
			LEFT JOIN `tabCustomer` c ON c.name = so.customer
			WHERE os.name IN %(o)s""", {"o": outturns}, as_dict=True):
			booking[o.name] = o
	rows, total = [], frappe._dict(bags=0, pockets=0, kg=0)
	for r in doc.items:
		if not r.get("custom_outturn_number"):
			continue
		b = booking.get(r.custom_outturn_number) or {}
		grade = (r.item_name or r.item_code or "").replace("Coffee Grade ", "")
		row = frappe._dict(outgrower=r.get("custom_outgrower") or b.get("customer_name") or "", outturn=r.custom_outturn_number,
			grade=grade, bags=flt(r.get("custom_no_of_bags")), pockets=flt(r.get("custom_no_of_pockets")), kg=flt(r.qty))
		rows.append(row)
		total.bags += row.bags
		total.pockets += row.pockets
		total.kg += row.kg
	estate = bool(booking) and all(b.get("is_internal_customer") for b in booking.values())
	return {"doc": doc, "rows": rows, "total": total, "kind": "Estate coffee" if estate else "Outgrower coffee",
		"url": get_url(doc.get_url()), "logo": DISPATCH_LOGO,
		# who submitted the note (its last change), not whoever sends or resends the email
		"submitted_by": frappe.db.get_value("User", doc.modified_by, "full_name") or doc.modified_by,
		# who approved it before the truck left (upande_coffee.dispatch_approval)
		"approval": _approval_of(doc)}


def _approval_of(doc):
	if not doc.meta.has_field("custom_dispatch_approvals"):
		return None
	from upande_coffee.dispatch_approval import state_info

	return state_info(doc)


def send_dispatch_email(doc, recipients, demo=False):
	ctx = dispatch_email_context(doc)
	ctx["demo"] = demo
	frappe.sendmail(
		recipients=recipients,
		sender=_sender(),
		subject=("[Demo] " if demo else "") + "Coffee dispatched: {0}, {1:,.0f} kg to {2}".format(
			doc.name, ctx["total"].kg, doc.customer_name or doc.customer),
		message=frappe.render_template(DISPATCH_EMAIL_TEMPLATE, ctx),
		attachments=[frappe.attach_print(doc.doctype, doc.name, file_name=doc.name, print_format=DISPATCH_PRINT_FORMAT)],
		reference_doctype=doc.doctype,
		reference_name=doc.name,
	)


def _sender():
	"""Shown as Kaitet Limited, sent through the site's default outgoing account. Mail from the
	kaitetlimited@gmail.com account was filtered out by most of the recipients' inboxes (2026-12-17)."""
	email = frappe.db.get_value("Email Account", {"default_outgoing": 1, "enable_outgoing": 1}, "email_id")
	return "Kaitet Limited <{0}>".format(email) if email else None


def email_on_submit(doc, method=None):
	"""Delivery Note on_submit: email the coffee dispatch note (queued; never blocks the submit)."""
	try:
		if not is_coffee_dispatch(doc):
			return
		if frappe.db.get_value("Server Script", HOTFIX_SCRIPT, "disabled") == 0:
			return
		if not frappe.get_meta("Coffee Settings").has_field("dispatch_email_recipients"):
			return
		recipients = dispatch_email_recipients()
		if recipients:
			send_dispatch_email(doc, recipients)
	except Exception:
		frappe.log_error(title="Coffee dispatch email failed", reference_doctype=doc.doctype, reference_name=doc.name)


@frappe.whitelist()
def send_demo_email(name, to=None):
	"""Send one dispatch email for an existing note to yourself (or `to`), marked Demo."""
	frappe.only_for(["System Manager", "Coffee Harvest Manager"])
	doc = frappe.get_doc("Delivery Note", name)
	doc.check_permission("read")
	send_dispatch_email(doc, [to or frappe.session.user], demo=True)
	return {"sent_to": to or frappe.session.user}
