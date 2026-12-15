# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Dashboard entry points for moving one drying table to the bins early."""

import frappe

from upande_coffee.post_harvest import takeoff
from upande_coffee.upande_coffee.doctype.drying_assignment import drying_assignment as da


@frappe.whitelist()
def table_contents(drying_table):
	return da.table_contents(drying_table)


@frappe.whitelist(methods=["POST"])
def move_table_to_bin(assignment, drying_table, outputs, moisture_pct=None, posting_date=None):
	return da.move_table_to_bin(assignment, drying_table, outputs, moisture_pct, posting_date)


@frappe.whitelist(methods=["POST"])
def undo_table_move(assignment, drying_table):
	return da.undo_table_move(assignment, drying_table)


@frappe.whitelist()
def tables_on(assignment, coffee_type):
	"""Tables of this assignment still holding the coffee type: the picker for a trip's emptied tables."""
	frappe.has_permission("Drying Assignment", "read", assignment, throw=True)
	doc = frappe.get_doc("Drying Assignment", assignment)
	return list((takeoff.still_on(doc).get(coffee_type) or {}).get("tables_on") or [])
