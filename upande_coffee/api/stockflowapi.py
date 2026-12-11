# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Dashboard entry points for moving one drying table to the bins early."""

import frappe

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
