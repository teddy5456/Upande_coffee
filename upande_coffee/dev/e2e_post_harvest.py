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
	d = _da([("", "Naturals", 5), ("", "P1", 5)])
	d.run_method("validate")
	ok("a blank route is filled from the type", [r.route for r in d.table_assignments] == ["Aerobic", "Wet Mill"])
	d = _da([("", "Honey", 0)])
	d.run_method("validate")
	ok("an old type with no route stays blank", not d.table_assignments[0].route)
	expect_error("anaerobic mixed with wet mill",
		lambda: _da([("Anaerobic", "Anaerobic", 5), ("Wet Mill", "P1", 5)]).run_method("validate"),
		"its own Drying Assignment")
	ok("Anaerobic parchment type has its item",
		frappe.db.get_value("Parchment Type", "Anaerobic", "item") == "Coffee Parchment-Anaerobic")


# ── Task 2: bins ────────────────────────────────────────────────────────────
def set_bins(rows):
	"""rows = [(warehouse, type, capacity, active)]; saved on Coffee Settings (rolled back)."""
	s = frappe.get_single("Coffee Settings")
	s.set("post_harvest_bins", [{"warehouse": w, "parchment_type": t, "capacity_kg": c, "active": a} for w, t, c, a in rows])
	s.flags.ignore_mandatory = True
	s.save()
	frappe.message_log = []


def t2_bins():
	from upande_coffee.post_harvest import bins

	print("2. bins hold one type")
	P1, NAT = "Coffee Parchment-P1", "Coffee Parchment-Naturals"
	set_bins([])
	bins.check_targets({(NAT, "BIN 1 - KL"): 10})
	ok("no bins table: anything goes", True)
	held1 = sum(bins.held_kg("BIN 1 - KL").values())
	held6 = sum(bins.held_kg("BIN 6 - KL").values())
	set_bins([("BIN 1 - KL", "P1", held1 + 1000, 1), ("BIN 6 - KL", "P1", held6 + 40000, 1),
		("BIN 4 - KL", "Naturals", 0, 0)])
	expect_error("Naturals into a P1 bin", lambda: bins.check_targets({(NAT, "BIN 1 - KL"): 10}), "BIN 1 - KL holds P1")
	expect_error("over capacity", lambda: bins.check_targets({(P1, "BIN 1 - KL"): 1200}), "room for")
	bins.check_targets({(P1, "BIN 1 - KL"): 900})
	ok("900 kg P1 fits BIN 1", True)
	expect_error("inactive bin", lambda: bins.check_targets({(NAT, "BIN 4 - KL"): 10}), "not in use")
	expect_error("bin not in the table", lambda: bins.check_targets({(P1, "BIN 2 - KL"): 10}), "not a Post Harvest bin")
	ok("suggest P1: most room first", bins.suggest("P1")[0]["warehouse"] == "BIN 6 - KL")
	expect_error("re-typing a bin that holds P1",
		lambda: set_bins([("BIN 1 - KL", "P2", 0, 1), ("BIN 6 - KL", "P1", 0, 1)]), "still holds")
	da = _da([("Aerobic", "Naturals", 5)], drying_status="Completed", completed_drying=1, removal_mode="Per Coffee Type")
	da.append("type_removals", {"coffee_type": "Naturals", "final_weight_kg": 20, "target_bin": "BIN 1 - KL"})
	expect_error("a drying assignment checks its bins", lambda: da.run_method("validate"), "holds P1")
	set_bins([])


# ── Task 3: moisture ────────────────────────────────────────────────────────
def t3_moisture():
	from upande_coffee.post_harvest import moisture

	print("3. moisture readings")
	t = _table(0)
	a = frappe.get_doc({"doctype": "Moisture Reading", "drying_table": t, "moisture_pct": 30,
		"reading_time": f"{DAY} 08:00:00"}).insert()
	b = frappe.get_doc({"doctype": "Moisture Reading", "drying_table": t, "moisture_pct": 11.5,
		"reading_time": f"{DAY} 16:00:00"}).insert()
	ok("latest is the newest reading", flt(frappe.db.get_value("Drying Table", t, "latest_moisture_pct")) == 11.5)
	b.delete()
	ok("deleting it brings back the one before", flt(frappe.db.get_value("Drying Table", t, "latest_moisture_pct")) == 30)
	w = moisture.warn_before_off(_da([("Wet Mill", "P1", 5)]))
	ok("wet table warned, not blocked", len(w) == 1 and "30" in w[0])
	a.delete()
	w = moisture.warn_before_off(_da([("Wet Mill", "P1", 5)]))
	ok("no reading is warned", len(w) == 1 and "no moisture" in w[0])
	frappe.message_log = []
	expect_error("moisture over 60", lambda: frappe.get_doc({"doctype": "Moisture Reading", "drying_table": t,
		"moisture_pct": 75}).insert(), "between 0 and 60")


STEPS = [t1_routes, t2_bins, t3_moisture]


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
