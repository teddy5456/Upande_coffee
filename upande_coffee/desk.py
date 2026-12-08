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
LOGO = "/assets/upande_coffee/images/upande-coffee-logo.svg"
# (label, link, logo): the Coffee tile, and Post Harvest (drying to clean coffee)
# Post Harvest is only for the coffee roles (Frappe hides an icon with roles from everyone else)
PH_ROLES = ["System Manager", "Coffee Harvest Manager", "Coffee Harvest User", "Coffee Clerk", "Coffee Receiver"]
TILES = [
	(LABEL, "/app/coffee", LOGO, None),
	("Post Harvest", "/app/post-harvest", "/assets/upande_coffee/images/post-harvest.svg", PH_ROLES),
]


def ensure_desktop_icon():
	for label, link, logo, roles in TILES:
		try:
			icon = _icon(label, link, logo, roles)
			_add_to_saved_layouts(icon, roles)
		except Exception:
			frappe.log_error(title=f"Coffee: could not set up the {label} desk tile")


def _icon(label=LABEL, link="/app/coffee", logo=LOGO, roles=None):
	name = frappe.db.get_value("Desktop Icon", {"label": label})
	if name:
		icon = frappe.get_doc("Desktop Icon", name)
		# a tile this app made keeps the current logo; a site's own tile stays as it is
		if icon.app == "upande_coffee" and icon.logo_url != logo:
			icon.db_set("logo_url", logo, update_modified=False)
		return icon
	icon = frappe.get_doc(
		{
			"doctype": "Desktop Icon",
			"label": label,
			"icon_type": "App",
			"link_type": "External",
			"link": link,
			"app": "upande_coffee",
			"logo_url": logo,
			"bg_color": "gray",
			# not standard: a standard icon saved in developer mode is
			# exported back into the app as JSON
			"standard": 0,
			"hidden": 0,
			"roles": [{"role": r} for r in roles or []],
		}
	)
	icon.insert(ignore_permissions=True)
	return icon


def _add_to_saved_layouts(icon, roles=None):
	"""Append the tile to every saved layout that lacks it. Where it is
	already there only this app's logo is refreshed: the user may have moved
	or hidden it, and a site's own tile is not ours to change."""
	if not frappe.db.exists("DocType", "Desktop Layout"):
		return
	entry = {
		key: icon.get(key)
		for key in ("label", "icon_type", "link_type", "link", "link_to", "logo_url", "app",
			"standard", "icon", "bg_color")
	}
	entry.update(name=icon.name, idx=0, restrict_removal=0, icon_image=None, parent_icon=None,
		hidden=0, child_icons=[])
	for row in frappe.get_all("Desktop Layout", fields=["name", "user", "layout"]):
		if roles and not set(roles) & set(frappe.get_roles(row.user)):
			continue
		try:
			layout = json.loads(row.layout or "[]")
		except ValueError:
			continue
		if not isinstance(layout, list):
			continue
		mine = _find(layout, icon.label)
		if mine is None:
			layout.append(entry)
		elif mine.get("app") == "upande_coffee" and mine.get("logo_url") != entry["logo_url"]:
			mine["logo_url"] = entry["logo_url"]  # the user's placement and hidden flag stay
		else:
			continue
		frappe.db.set_value("Desktop Layout", row.name, "layout", json.dumps(layout), update_modified=False)
		frappe.cache.hdel("desktop_icons", row.name)
		frappe.cache.hdel("bootinfo", row.name)


def _find(entries, label=LABEL):
	for e in entries or []:
		if not isinstance(e, dict):
			continue
		if e.get("label") == label:
			return e
		found = _find(e.get("child_icons"), label)
		if found is not None:
			return found
	return None
