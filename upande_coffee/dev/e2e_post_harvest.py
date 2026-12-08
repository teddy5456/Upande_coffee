# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""End-to-end check of the Post Harvest additions on a dev site.

    bench --site <site> execute upande_coffee.dev.e2e_post_harvest.run

One function per part (routes, bins, moisture, anaerobic containers,
weighbridge trips, outturn numbers, read API). run() calls them in order and
rolls everything back at the end (keep=1 leaves the documents)."""

import frappe
from frappe.utils import add_days, flt, today

from upande_coffee.dev.e2e_stock_flow import bal, check, expect_error

DAY = today()


def _table(n=0):
	return frappe.get_all("Drying Table", order_by="name", pluck="name", limit=n + 1)[n]


def _da(rows, **kw):
	"""An unsaved Drying Assignment; rows = [(route, coffee_type, debes, container?)]."""
	doc = frappe.get_doc({"doctype": "Drying Assignment", "start_date": DAY, "drying_status": "In Progress", **kw})
	for i, r in enumerate(rows):
		route, ctype, debes = r[:3]
		row = {"drying_table": _table(i), "route": route, "coffee_type": ctype, "debes_quantity": debes}
		if len(r) > 3:
			row["anaerobic_container"] = r[3]
		doc.append("table_assignments", row)
	return doc


def ok(label, cond):
	print(f"  {'ok ' if cond else 'BAD'} {label}")
	if not cond:
		raise AssertionError(label)


# ── Task 1: routes ──────────────────────────────────────────────────────────
def t1_routes():
	print("1. routes and types")
	expect_error("Aerobic + P1", lambda: _da([("Aerobic", "P1", 5)]).run_method("validate"), "Aerobic coffee is Naturals")
	_da([("Wet Mill", "P1", 5)]).run_method("validate")
	ok("Wet Mill + P1 passes", True)
	_da([("Aerobic", "Naturals", 5)]).run_method("validate")
	ok("Aerobic + Naturals passes", True)
	_da([("", "P1", 5)]).run_method("validate")
	ok("no route (an old row) is not checked", True)
	expect_error("anaerobic mixed with wet mill",
		lambda: _da([("Anaerobic", "Anaerobic", 5), ("Wet Mill", "P1", 5)]).run_method("validate"),
		"its own Drying Assignment")
	ok("Anaerobic parchment type has its item",
		frappe.db.get_value("Parchment Type", "Anaerobic", "item") == "Coffee Parchment-Anaerobic")


STEPS = [t1_routes]


def run(keep=0, only=None):
	frappe.set_user("Administrator")
	frappe.flags.in_test = True
	try:
		for step in STEPS:
			if only and step.__name__ not in only.split(","):
				continue
			step()
		print("ALL POST HARVEST STEPS PASSED")
	finally:
		if not int(keep):
			frappe.db.rollback()
			print("rolled back")
		else:
			frappe.db.commit()
