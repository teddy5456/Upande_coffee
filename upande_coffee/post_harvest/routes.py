# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""How cherry reaches the drying tables, and which parchment it becomes.

Wet Mill: pulped and graded (P1, P2, P3, PL, Mbuni). Aerobic: straight onto the
tables as Naturals. Anaerobic: fermented in a container first, its own type.
A row with no route (written before routes existed) is not checked."""

import frappe
from frappe import _
from frappe.utils import flt

from upande_coffee import parchment

ROUTE_TYPES = {
	"Wet Mill": {"P1", "P2", "P3", "PL", "Mbuni"},
	"Aerobic": {"Naturals"},
	"Anaerobic": {"Anaerobic"},
}


def _loaded(da):
	return [r for r in da.table_assignments if flt(r.debes_quantity) > 0]


def is_anaerobic(da):
	return any(r.get("route") == "Anaerobic" for r in _loaded(da))


def container_of(da):
	for r in _loaded(da):
		if r.get("route") == "Anaerobic" and r.get("anaerobic_container"):
			return r.anaerobic_container
	return None


def route_for_type(coffee_type):
	ptype = parchment.parchment_type_for(coffee_type, throw=False)
	for route, types in ROUTE_TYPES.items():
		if ptype in types:
			return route
	return None


def check_rows(da):
	for r in _loaded(da):
		if not r.coffee_type:
			continue
		if not r.get("route"):
			# blank: the type says where it came from (old types like Honey stay blank)
			r.route = route_for_type(r.coffee_type)
		route = r.get("route")
		if not route:
			continue
		allowed = ROUTE_TYPES.get(route)
		if allowed is None:
			frappe.throw(_("Row {0}: unknown route {1}.").format(r.idx, route))
		if parchment.parchment_type_for(r.coffee_type) not in allowed:
			frappe.throw(_("Row {0}: {1} coffee is {2}, not {3}.").format(
				r.idx, route, ", ".join(sorted(allowed)), r.coffee_type))

	if is_anaerobic(da):
		rows = _loaded(da)
		if any(r.get("route") != "Anaerobic" for r in rows):
			frappe.throw(_("Anaerobic coffee comes out of its container on a different day: it goes on its own "
				"Drying Assignment. Move the other rows to the day's wet mill assignment."))
		containers = {r.get("anaerobic_container") for r in rows}
		if len(containers) != 1 or None in containers or "" in containers:
			frappe.throw(_("Every anaerobic row needs the same Anaerobic Container (the one being emptied)."))


def source_warehouse(da):
	"""Where this assignment's cherry comes from: its container, or the wet mill."""
	if is_anaerobic(da):
		container = container_of(da)
		return frappe.db.get_value("Anaerobic Container", container, "warehouse")
	return frappe.get_cached_doc("Coffee Settings").wet_mill_warehouse
