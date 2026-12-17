# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Bins in Coffee Settings → Bins.

With the table empty nothing is checked (as before). Once it has rows, dry
coffee off the tables may only go to an in-use bin, within its capacity, and,
when the bin is given a parchment type, only coffee of that type. A bin with
no type is a mixed bin: each type is still its own item in it, so the bin's
stock reads by type."""

import frappe
from frappe import _
from frappe.utils import flt

from upande_coffee import parchment


def bin_rows(active_only=True):
	rows = frappe.get_single("Coffee Settings").get("post_harvest_bins") or []
	return [
		frappe._dict(warehouse=r.warehouse, parchment_type=r.parchment_type, capacity_kg=flt(r.capacity_kg),
			active=int(r.active or 0))
		for r in rows if r.warehouse and (r.active or not active_only)
	]


def held_kg(warehouse):
	"""{item: kg} of coffee parchment in the bin now."""
	items = list(parchment.type_items())
	if not items:
		return {}
	return {
		r.item_code: flt(r.actual_qty, 3)
		for r in frappe.get_all("Bin", filters={"warehouse": warehouse, "item_code": ["in", items]},
			fields=["item_code", "actual_qty"])
		if abs(flt(r.actual_qty)) > 0.001
	}


def held_by_type(warehouse):
	types = parchment.type_items()
	out = {}
	for item, kg in held_kg(warehouse).items():
		t = types.get(item, item)
		out[t] = flt(out.get(t, 0) + kg, 3)
	return out


def contents(warehouse):
	"""What the bin holds now, one row per parchment type, most kg first:
	[{"item", "parchment_type", "kg"}]. Only positive stock counts."""
	types = parchment.type_items()
	rows = [{"item": item, "parchment_type": types.get(item, item), "kg": kg}
		for item, kg in held_kg(warehouse).items() if kg > 0.001]
	# old generic (ungraded) parchment left in a bin does not make it mixed when a real type is there
	legacy = frappe.get_cached_doc("Coffee Settings").parchment_item
	if any(r["item"] != legacy for r in rows):
		rows = [r for r in rows if r["item"] != legacy]
	return sorted(rows, key=lambda r: -r["kg"])


def bin_item(warehouse, wanted=None):
	"""The parchment item coffee leaving this bin is: the bin's fixed type in
	Coffee Settings → Bins when it has one, else the one type the bin holds now.
	Bins are filled with whatever is available, so a bin with no fixed type is
	read from its stock. Throws when it holds nothing or several types: someone
	has to say which type left.

	`wanted` is the parchment item the weighbridge operator picked: it is used when
	the bin can hold it (its fixed type, or among what it holds now), else this throws
	so the office checks the trip."""
	row = next((r for r in bin_rows(active_only=False) if r.warehouse == warehouse), None)
	held = None
	if wanted:
		types = parchment.type_items()
		label = types.get(wanted, wanted)
		if row and row.parchment_type:
			fixed = parchment.item_for_type(row.parchment_type)
			if fixed != wanted:
				frappe.throw(_("the operator picked {0} but {1} is a {2} bin.").format(label, warehouse, row.parchment_type))
			return fixed
		held = contents(warehouse)
		if any(r["item"] == wanted for r in held):
			return wanted
		frappe.throw(_("the operator picked {0} but {1} holds {2}.").format(label, warehouse,
			", ".join(f"{r['parchment_type']} {flt(r['kg'], 0):,.0f} kg" for r in held) or _("no parchment")))
	if row and row.parchment_type:
		return parchment.item_for_type(row.parchment_type)
	held = contents(warehouse)
	if not held:
		frappe.throw(_("{0} shows no parchment in stock: choose the type.").format(warehouse))
	if len(held) > 1:
		frappe.throw(_("{0} holds {1}: choose the type.").format(
			warehouse, ", ".join(f"{r['parchment_type']} {flt(r['kg'], 0):,.0f} kg" for r in held)))
	return held[0]["item"]


def single_item(warehouse):
	"""The one parchment item a bin holds now (its fixed type first), else "" (empty or mixed)."""
	row = next((r for r in bin_rows(active_only=False) if r.warehouse == warehouse), None)
	if row and row.parchment_type:
		return parchment.item_for_type(row.parchment_type)
	held = contents(warehouse)
	return held[0]["item"] if len(held) == 1 else ""


def _room(row):
	if not flt(row.capacity_kg):
		return None
	return flt(row.capacity_kg - sum(held_kg(row.warehouse).values()), 3)


def check_targets(item_bin_kg):
	"""item_bin_kg = {(parchment item, bin warehouse): kg} about to go into bins."""
	rows = {r.warehouse: r for r in bin_rows(active_only=False)}
	if not rows:
		return
	types = parchment.type_items()
	adding = {}
	for (item, wh), kg in item_bin_kg.items():
		row = rows.get(wh)
		if not row:
			frappe.throw(_("{0} is not a Post Harvest bin. Add it in Coffee Settings → Bins.").format(wh))
		if not row.active:
			frappe.throw(_("{0} is not in use (Coffee Settings → Bins).").format(wh))
		ptype = types.get(item, item)
		if row.parchment_type and row.parchment_type != ptype:
			frappe.throw(_("{0} holds {1}, not {2}. Choose a {2} bin.").format(wh, row.parchment_type, ptype))
		adding[wh] = flt(adding.get(wh, 0) + flt(kg), 3)
	for wh, kg in adding.items():
		room = _room(rows[wh])
		if room is not None and kg > room + 0.001:
			frappe.throw(_("{0} has room for {1} kg, not {2} kg.").format(wh, flt(max(room, 0), 1), flt(kg, 1)))


def suggest(parchment_type, kg=0):
	"""In-use bins of this type, most room first."""
	out = []
	for r in bin_rows():
		if r.parchment_type and r.parchment_type != parchment_type:
			continue
		held = flt(sum(held_kg(r.warehouse).values()), 3)
		room = _room(r)
		out.append({"warehouse": r.warehouse, "held_kg": held, "room_kg": room,
			"fits": room is None or room + 0.001 >= flt(kg), "mixed": not r.parchment_type})
	out.sort(key=lambda x: (not x["fits"], -(x["room_kg"] if x["room_kg"] is not None else 1e12)))
	return out


def check_settings(settings):
	seen = set()
	before = {}
	if not settings.is_new():
		old = settings.get_doc_before_save()
		before = {r.warehouse: r.parchment_type for r in (old.get("post_harvest_bins") if old else []) or []}
	warnings = []
	for r in settings.get("post_harvest_bins") or []:
		if r.warehouse in seen:
			frappe.throw(_("Bins row {0}: {1} is listed twice.").format(r.idx, r.warehouse))
		seen.add(r.warehouse)
		held = held_by_type(r.warehouse)
		was = before.get(r.warehouse)
		if was and r.parchment_type != was and flt(held.get(was)) > 0:
			frappe.throw(_("{0} still holds {1} kg of {2}: empty it before making it a {3} bin.").format(
				r.warehouse, flt(held[was], 1), was, r.parchment_type or _("blank")))
		others = {t: kg for t, kg in held.items() if t != r.parchment_type and kg > 0}
		if others and r.parchment_type:
			warnings.append(_("{0} also holds {1}: move it to its own bins.").format(
				r.warehouse, ", ".join(f"{flt(kg, 1)} kg {t}" for t, kg in others.items())))
	if warnings:
		frappe.msgprint("<br>".join(warnings), title=_("Mixed bins"), indicator="orange")


DEFAULTS = {"bag_tare_kg": 0.6, "target_moisture_pct": 12, "outturn_lot_resets": "Every season"}


def ensure_defaults():
	"""A Single's new field has no row until the Single is saved, and a save
	stores it as 0 / empty, not as the field's default (0 kg bag tare would
	silently weigh the bags as coffee). Write the defaults while they are unset."""
	for field, value in DEFAULTS.items():
		row = frappe.db.sql("select value from `tabSingles` where doctype='Coffee Settings' and field=%s", field)
		if not row or row[0][0] in (None, "", "0", "0.0"):
			if not frappe.db.get_default(f"coffee_post_harvest_default_{field}"):
				frappe.db.set_single_value("Coffee Settings", field, value)
				frappe.db.set_default(f"coffee_post_harvest_default_{field}", 1)


def seed():
	"""after_migrate: fill an empty Bins table from the BIN warehouses that hold
	typed parchment, each given the type it holds most of. Nothing is added
	while every bin holds only the old generic parchment. Runs once: a table
	someone empties on purpose is not filled again."""
	ensure_defaults()
	try:
		if frappe.db.get_default("coffee_post_harvest_bins_seeded"):
			return
		settings = frappe.get_single("Coffee Settings")
		if settings.get("post_harvest_bins"):
			frappe.db.set_default("coffee_post_harvest_bins_seeded", 1)
			return
		rows = []
		for wh in parchment.bin_warehouses():
			held = {t: kg for t, kg in held_by_type(wh).items() if frappe.db.exists("Parchment Type", t) and kg > 0}
			if held:
				rows.append({"warehouse": wh, "parchment_type": max(held, key=held.get), "active": 1})
		if not rows:
			return
		for r in rows:
			settings.append("post_harvest_bins", r)
		settings.flags.ignore_permissions = True
		settings.flags.ignore_mandatory = True
		settings.save()
		frappe.db.set_default("coffee_post_harvest_bins_seeded", 1)
	except Exception:
		frappe.log_error(title="Coffee: could not seed the Post Harvest bins")
