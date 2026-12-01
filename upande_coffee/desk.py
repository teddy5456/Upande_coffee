# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""The Coffee tile on the v16 desk.

The app never shipped a Desktop Icon (live's was made by hand), and Frappe's
own icon generation can abort part-way ("'NoneType' object has no attribute
'startswith'" from another app's icon), so a fresh install had no tile at all.
Frappe also draws each user's desk from their saved Desktop Layout and adds
nothing to it for apps installed later -- so the tile has to be put there too.
"""

import json

import frappe

LABEL = "Coffee"


def ensure_desktop_icon():
	try:
		icon = _icon()
		_add_to_saved_layouts(icon)
	except Exception:
		frappe.log_error(title="Coffee: could not set up the desk tile")


def _icon():
	name = frappe.db.get_value("Desktop Icon", {"label": LABEL})
	if name:
		return frappe.get_doc("Desktop Icon", name)  # a site's own tile stays as it is
	icon = frappe.get_doc(
		{
			"doctype": "Desktop Icon",
			"label": LABEL,
			"icon_type": "App",
			"link_type": "External",
			"link": "/app/coffee",
			"app": "upande_coffee",
			"logo_url": "/assets/upande_coffee/images/endebess_logo.png",
			"bg_color": "gray",
			# not standard: a standard icon saved in developer mode is
			# exported back into the app as JSON
			"standard": 0,
			"hidden": 0,
		}
	)
	icon.insert(ignore_permissions=True)
	return icon


def _add_to_saved_layouts(icon):
	"""Append the tile to every saved layout that lacks it; never touch one
	that has it (the user may have moved or hidden it)."""
	if not frappe.db.exists("DocType", "Desktop Layout"):
		return
	entry = {
		key: icon.get(key)
		for key in ("label", "icon_type", "link_type", "link", "link_to", "logo_url", "app",
			"standard", "icon", "bg_color")
	}
	entry.update(name=icon.name, idx=0, restrict_removal=0, icon_image=None, parent_icon=None,
		hidden=0, child_icons=[])
	for row in frappe.get_all("Desktop Layout", fields=["name", "layout"]):
		try:
			layout = json.loads(row.layout or "[]")
		except ValueError:
			continue
		if not isinstance(layout, list) or _has(layout):
			continue
		layout.append(entry)
		frappe.db.set_value("Desktop Layout", row.name, "layout", json.dumps(layout), update_modified=False)
		frappe.cache.hdel("desktop_icons", row.name)
		frappe.cache.hdel("bootinfo", row.name)


def _has(entries):
	for e in entries or []:
		if isinstance(e, dict) and (e.get("label") == LABEL or _has(e.get("child_icons"))):
			return True
	return False
