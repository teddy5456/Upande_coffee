# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Coffee's side of Weights & Scales: the seeded Coffee crop and load types (in
Sensor Settings), the Delivery Note link
field, and read access to tickets for the coffee roles that allocate them."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

# (load type, direction, party type, allocation handler, ask_bags, ask_batch, link kind)
LOAD_TYPES = (
	("Cherry → wet mill", "Incoming", "", "Coffee Cherry Intake", 0, 0, "pickup"),
	("Cherry → drying tables", "Incoming", "", "Coffee Cherry Intake", 0, 0, "pickup"),
	("Tables → storage bins", "Incoming", "", "Coffee Drying Removal", 1, 0, "bin"),
	("Bins → dry mill", "Incoming", "", "Coffee Internal Intake", 1, 1, "bin"),
	("Outgrower parchment in", "Incoming", "Customer", "Coffee Outgrower Intake", 1, 1, "booking"),
	("Clean coffee out", "Outgoing", "Customer", "Coffee Dispatch", 1, 1, ""),
	("Bin → bin", "Incoming", "", "Coffee Bin Transfer", 0, 0, "bin_pair"),
)
# Added after the first seed: a site seeded before gets it once (Coffee Settings
# bin_to_bin_seeded marks that), and a site that deletes it does not get it back.
BIN_TO_BIN = LOAD_TYPES[-1]
# Load types whose trip takes stock out of the picked location (blank = in).
LINK_FLOWS = {"Bins → dry mill": "Out"}
LINK_LABELS = {"pickup": "Pickup", "bin": "Bin", "bin_pair": "From / to bin", "booking": "Outgrower booking"}
# Upande palette, one per stage: cherry red, tables amber, coffee browns, outgrower teal, dispatch ink, bin brown.
COLOURS = ("#b91c1c", "#d9962e", "#8a6437", "#53381c", "#228883", "#1c1b19", "#8a6437")
# The first seed's colours; a load type still carrying one is recoloured, a hand-picked colour is kept.
OLD_COLOURS = {"#C0392B", "#E67E22", "#8E6E53", "#6D4C41", "#13A89E", "#0B2545"}

ALLOCATOR_ROLES = ("Coffee Harvest Manager", "Coffee Receiver")
READ_DOCTYPES = ("Weighbridge Ticket",)
# Coffee Receiver's read ships in harvest_pickup.json; a site that already
# customised Harvest Pickup's permissions (live Kaitet) ignores that file, so it
# gets a Custom DocPerm row there — and only there, so no site is newly frozen.
CUSTOMISED_ONLY = ("Harvest Pickup",)


def after_migrate():
	for step in AFTER_MIGRATE_STEPS:
		try:
			step()
		except Exception:
			frappe.log_error(title=f"upande_coffee weighbridge setup: {step.__name__}")


CROP = "Coffee"
CROP_UNITS = ("Bags", "Cherry", "Parchment")
CROP_FIELDS = (("item", "Item / grade"), ("unit", "Load"), ("batch", "Batch / lot"))
SETTINGS = "Sensor Settings"


def ensure_load_types():
	"""Seed the Coffee crop and the coffee load types into Sensor Settings →
	Weights & Scales once. Users may rename, edit, deactivate or delete them afterwards.

	Coffee Settings `load_types_seeded` marks that it has run: the first seed, and
	the one-time fill of link kind / label / flow on a site seeded before those
	existed, happen only while it is off. After that a value the site blanks, or
	the load types it deletes, stay that way (Bin → bin has its own marker)."""
	if not frappe.db.exists("DocType", "Weighing Load Type"):
		return
	settings = frappe.get_doc(SETTINGS)
	changed = False
	def add_row(name, direction, party_type, handler, bags, batch, kind, colour, crop=CROP):
		settings.append("load_types", {
			"crop": crop, "load_type": name, "direction": direction, "active": 1, "party_type": party_type,
			"allocation_handler": handler, "ask_bags": bags, "ask_batch": batch, "ask_remarks": 1, "color": colour,
			"link_kind": kind, "link_label": LINK_LABELS.get(kind, ""),
			"link_flow": LINK_FLOWS.get(name, ""),
		})

	bin_to_bin_seeded = frappe.db.get_single_value("Coffee Settings", "bin_to_bin_seeded", cache=False)
	seeded = frappe.db.get_single_value("Coffee Settings", "load_types_seeded", cache=False)
	coffee_rows = [r for r in settings.load_types if (r.allocation_handler or "").startswith("Coffee ")]
	if coffee_rows:
		# Seeded before: a renamed or removed Coffee crop is the site's choice, not re-added.
		if not bin_to_bin_seeded:
			name, direction, party_type, handler, bags, batch, kind = BIN_TO_BIN
			if not any((r.load_type or "").casefold() == name.casefold() or r.allocation_handler == handler
					for r in settings.load_types):
				# under the crop the site's coffee load types carry now (it may have renamed Coffee)
				add_row(name, direction, party_type, handler, bags, batch, kind, COLOURS[-1], crop=coffee_rows[0].crop)
				changed = True
		for (name, *_rest, kind), colour in zip(LOAD_TYPES, COLOURS):
			handler = _rest[2]
			rows = [r for r in settings.load_types if r.load_type == name]
			for r in rows:
				if (r.color or "").upper() in OLD_COLOURS:
					r.color = colour
					changed = True
				if seeded:
					continue  # filled once already: a blank now is the site's choice
				# A link kind or label already chosen (or deliberately blank on a row we did not seed) stays.
				if kind and not r.link_kind and r.allocation_handler == handler:
					r.link_kind = kind
					changed = True
				if (r.link_kind or "") and not r.link_label:
					r.link_label = LINK_LABELS.get(r.link_kind, "")
					changed = True
				if LINK_FLOWS.get(name) and not r.link_flow and r.allocation_handler == handler:
					r.link_flow = LINK_FLOWS[name]
					changed = True
	elif not seeded:
		if not any((r.crop or "").casefold() == CROP.casefold() for r in settings.crops):
			settings.append("crops", {"crop": CROP, "active": 1, "units": "\n".join(CROP_UNITS)})
			for field, label in CROP_FIELDS:
				settings.append("fields", {"crop": CROP, "field": field, "label": label, "show": "auto"})
		have = {(r.load_type or "").casefold() for r in settings.load_types}
		for (name, direction, party_type, handler, bags, batch, kind), colour in zip(LOAD_TYPES, COLOURS):
			if name.casefold() in have:
				continue
			add_row(name, direction, party_type, handler, bags, batch, kind, colour)
			changed = True
	if changed:
		settings.flags.ignore_permissions = True
		settings.flags.ignore_mandatory = True
		settings.save()
	if not bin_to_bin_seeded:
		frappe.db.set_single_value("Coffee Settings", "bin_to_bin_seeded", 1)
	if not seeded:
		frappe.db.set_single_value("Coffee Settings", "load_types_seeded", 1)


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
			],
			"Sales Order": [
				{
					"fieldname": "custom_estate_week",
					"fieldtype": "Data",
					"label": "Estate Week",
					"insert_after": "po_no",
					"read_only": 1,
					"no_copy": 1,
					"search_index": 1,
					"module": "Upande Coffee",
				}
			],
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


# ── ticket print defaults ─────────────────────────────────────────────────────
DEFAULT_LOGO = "endebess_coffee_logo.png"
DEFAULT_COMPANY = "Endebess Coffee"


def ensure_print_defaults():
	"""The Endebess Coffee logo and name as the global ticket print defaults, set only
	where Sensor Settings has none: a value already set is never overwritten, and other
	farms override them per scale. The logo is a public File attached to Sensor Settings,
	made once from the app image (reused, not copied, on later runs)."""
	if not frappe.db.exists("DocType", SETTINGS):
		return
	meta = frappe.get_meta(SETTINGS)
	if meta.has_field("print_logo") and not frappe.db.get_single_value(SETTINGS, "print_logo", cache=False):
		url = frappe.db.get_value("File", {"attached_to_doctype": SETTINGS, "attached_to_name": SETTINGS,
			"file_name": DEFAULT_LOGO, "is_private": 0}, "file_url")
		if not url:
			path = frappe.get_app_path("upande_coffee", "public", "images", DEFAULT_LOGO)
			try:
				with open(path, "rb") as fh:
					content = fh.read()
			except OSError:
				# no image shipped: no logo, but the company name below is still seeded
				frappe.log_error(title=f"upande_coffee: default ticket logo {DEFAULT_LOGO} not found")
				content = None
			if content:
				f = frappe.get_doc({"doctype": "File", "file_name": DEFAULT_LOGO, "content": content, "is_private": 0,
					"attached_to_doctype": SETTINGS, "attached_to_name": SETTINGS})
				f.insert(ignore_permissions=True)
				url = f.file_url
		if url:
			frappe.db.set_single_value(SETTINGS, "print_logo", url)
	if meta.has_field("print_company_name") and not frappe.db.get_single_value(SETTINGS, "print_company_name", cache=False):
		frappe.db.set_single_value(SETTINGS, "print_company_name", DEFAULT_COMPANY)
	frappe.clear_document_cache(SETTINGS, SETTINGS)


def ensure_lot_list():
	"""The dry-mill outturn lot list (open estate lots) in Sensor Settings → Lists."""
	from upande_coffee.weighbridge.lots import sync_lot_list

	sync_lot_list()


AFTER_MIGRATE_STEPS = (ensure_load_types, ensure_custom_fields, ensure_permissions, ensure_print_defaults,
	ensure_lot_list)
