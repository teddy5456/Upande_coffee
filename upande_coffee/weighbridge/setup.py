# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Coffee's side of Weights & Scales: seeded load types, the Delivery Note link
field, and read access to tickets for the coffee roles that allocate them."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

# (load type, direction, party type, allocation handler, ask_bags, ask_batch)
LOAD_TYPES = (
	("Cherry → wet mill", "Incoming", "", "Coffee Cherry Intake", 0, 0),
	("Cherry → drying tables", "Incoming", "", "Coffee Cherry Intake", 0, 0),
	("Tables → storage bins", "Incoming", "", "Coffee Drying Removal", 1, 0),
	("Bins → dry mill", "Incoming", "", "Coffee Internal Intake", 1, 1),
	("Outgrower parchment in", "Incoming", "Customer", "Coffee Outgrower Intake", 1, 1),
	("Clean coffee out", "Outgoing", "Customer", "Coffee Dispatch", 1, 1),
)
# Upande palette, one per stage: cherry red, tables amber, coffee browns, outgrower teal, dispatch ink.
COLOURS = ("#b91c1c", "#d9962e", "#8a6437", "#53381c", "#228883", "#1c1b19")
# The first seed's colours; a load type still carrying one is recoloured, a hand-picked colour is kept.
OLD_COLOURS = {"#C0392B", "#E67E22", "#8E6E53", "#6D4C41", "#13A89E", "#0B2545"}

ALLOCATOR_ROLES = ("Coffee Harvest Manager", "Coffee Receiver")
READ_DOCTYPES = ("Weighbridge Ticket", "Weighbridge Load Type", "Weighbridge")
# Coffee Receiver's read ships in harvest_pickup.json; a site that already
# customised Harvest Pickup's permissions (live Kaitet) ignores that file, so it
# gets a Custom DocPerm row there — and only there, so no site is newly frozen.
CUSTOMISED_ONLY = ("Harvest Pickup",)


def after_migrate():
	for step in (ensure_load_types, ensure_custom_fields, ensure_permissions):
		try:
			step()
		except Exception:
			frappe.log_error(title=f"upande_coffee weighbridge setup: {step.__name__}")


def ensure_load_types():
	"""Seed the coffee load types once. Users may rename, edit or deactivate them."""
	if not frappe.db.table_exists("Weighbridge Load Type"):
		return
	if frappe.db.count("Weighbridge Load Type", {"allocation_handler": ["like", "Coffee %"]}):
		_recolour_seeded()
		return
	for (name, direction, party_type, handler, bags, batch), colour in zip(LOAD_TYPES, COLOURS):
		if frappe.db.exists("Weighbridge Load Type", name):
			continue
		frappe.get_doc(
			{
				"doctype": "Weighbridge Load Type",
				"load_type": name,
				"direction": direction,
				"party_type": party_type,
				"allocation_handler": handler,
				"ask_bags": bags,
				"ask_batch": batch,
				"ask_remarks": 1,
				"color": colour,
			}
		).insert(ignore_permissions=True)


def _recolour_seeded():
	for (name, *_rest), colour in zip(LOAD_TYPES, COLOURS):
		current = frappe.db.get_value("Weighbridge Load Type", name, "color")
		if current and current.upper() in OLD_COLOURS:
			frappe.db.set_value("Weighbridge Load Type", name, "color", colour, update_modified=False)


def ensure_custom_fields():
	create_custom_fields(
		{
			"Delivery Note": [
				{
					"fieldname": "weighbridge_ticket",
					"fieldtype": "Link",
					"label": "Weighbridge Ticket",
					"options": "Weighbridge Ticket",
					"insert_after": "customer",
					"read_only": 1,
					"allow_on_submit": 1,
					"no_copy": 1,
					"module": "Upande Coffee",
				}
			]
		},
		update=True,
	)


def ensure_permissions():
	"""The roles that allocate need to read the tickets they allocate."""
	from frappe.permissions import add_permission

	for doctype in READ_DOCTYPES + CUSTOMISED_ONLY:
		if not frappe.db.exists("DocType", doctype):
			continue
		if doctype in CUSTOMISED_ONLY and not frappe.db.exists("Custom DocPerm", {"parent": doctype}):
			continue
		for role in ALLOCATOR_ROLES:
			if not frappe.db.exists("Role", role):
				continue
			if frappe.db.exists("Custom DocPerm", {"parent": doctype, "role": role}):
				continue
			add_permission(doctype, role, 0)
