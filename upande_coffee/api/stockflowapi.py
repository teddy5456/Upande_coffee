# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Dashboard entry points for taking coffee off the drying tables in trips."""

import frappe

from upande_coffee.post_harvest import takeoff
from upande_coffee.upande_coffee.doctype.drying_assignment import drying_assignment as da


@frappe.whitelist()
def table_contents(drying_table):
	return da.table_contents(drying_table)


@frappe.whitelist(methods=["POST"])
def take_off(assignment, coffee_type, dry_kg, target_bin, emptied_tables=None, moisture_pct=None, posting_date=None):
	return takeoff.take_off(assignment, coffee_type, dry_kg, target_bin, emptied_tables, moisture_pct, posting_date)


@frappe.whitelist(methods=["POST"])
def undo_trip(assignment, stock_entry):
	return takeoff.undo_trip(assignment, stock_entry)


@frappe.whitelist()
def tables_on(assignment, coffee_type):
	"""Tables of this assignment still holding the coffee type: the picker for a trip's emptied tables."""
	frappe.has_permission("Drying Assignment", "read", assignment, throw=True)
	doc = frappe.get_doc("Drying Assignment", assignment)
	return list((takeoff.still_on(doc).get(coffee_type) or {}).get("tables_on") or [])
