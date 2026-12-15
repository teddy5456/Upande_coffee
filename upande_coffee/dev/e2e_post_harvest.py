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
	receipt(P1, 500, "BIN 1 - KL")  # BIN 1 holds some P1 whatever the site's data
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


# ── Task 4: anaerobic containers ────────────────────────────────────────────
BLOCK = "BLOCK BLK 1 - KL"


def cherry(kg, debes=None, day=None):
	"""A received pickup of kg cherry on day; returns its batch."""
	from frappe.model.workflow import apply_workflow

	day = day or DAY
	debes = debes or int(kg // 15) or 1
	if not frappe.db.exists("Harvester", "E2E-PICKER"):
		frappe.get_doc({"doctype": "Harvester", "harvester_id": "E2E-PICKER", "full_name": "E2E Picker"}).insert(
			ignore_mandatory=True)
	for _ in range(debes):
		frappe.get_doc({"doctype": "Harvest Log", "harvester_id": "E2E-PICKER", "block": BLOCK, "date": day}).insert()
	hp = frappe.get_doc({"doctype": "Harvest Pickup", "date": day,
		"block_pickups": [{"block": BLOCK, "bucket_count": debes, "weight_kg": kg}]}).insert()
	for action in ("Submit for Weighing", "Approve Weight", "Receive"):
		hp = apply_workflow(hp, action)
	return f"CHERRY-{day}"


def bin_wh(label):
	"""A bin warehouse made like BIN 1 (rolled back)."""
	name = f"{label} - KL"
	if not frappe.db.exists("Warehouse", name):
		w = frappe.copy_doc(frappe.get_doc("Warehouse", "BIN 1 - KL"))
		w.warehouse_name = label
		w.insert()
		frappe.flags.pop("warehouse_account_map", None)  # ERPNext caches it per request
	return name


def off_tables(da, rows):
	"""Finish a drying assignment with trips: rows = [(coffee_type, kg, bin)]. Each trip empties every
	table still holding that type, so the last one submits the assignment itself."""
	from upande_coffee.post_harvest.takeoff import _take_off, still_on

	da.reload()
	for t, kg, b in rows:
		_take_off(da.name, t, kg, b, still_on(da)[t]["tables_on"])
		da.reload()
	frappe.message_log = []
	return da


def t4_anaerobic():
	from upande_coffee.post_harvest import anaerobic, bins

	print("4. anaerobic containers")
	s = frappe.get_single("Coffee Settings")
	wet, tables = s.wet_mill_warehouse, s.drying_tables_warehouse
	from upande_coffee.dev.e2e_stock_flow import batch_bal

	batch = cherry(1000, 60)
	check("cherry in the wet mill", batch_bal(batch, wet), 1000)
	tank = frappe.get_doc({"doctype": "Anaerobic Container", "container_name": "E2E Tank", "capacity_kg": 500}).insert()
	ok("container got its own warehouse", bool(tank.warehouse))
	expect_error("more than the wet mill holds", lambda: anaerobic.fill(tank.name, batch, 1200), "Only 1000")
	expect_error("more than the container holds", lambda: anaerobic.fill(tank.name, batch, 600), "room for 500")
	anaerobic.fill(tank.name, batch, 300, DAY)
	check("300 kg out of the wet mill", batch_bal(batch, wet), 700)
	check("300 kg into the container", batch_bal(batch, tank.warehouse), 300)
	tank.reload()
	ok("container shows its batch", tank.current_batch == batch and flt(tank.cherry_kg) == 300)

	ana_bin = bin_wh("BIN E2E ANA")
	rows = [(r.warehouse, r.parchment_type, r.capacity_kg, r.active) for r in bins.bin_rows(active_only=False)]
	set_bins(rows + [(ana_bin, "Anaerobic", 0, 1)])
	ana_item = "Coffee Parchment-Anaerobic"
	on_tables = bal(ana_item, tables)
	wm = frappe.get_doc({"doctype": "Drying Assignment", "batch": batch, "start_date": DAY, "drying_status": "In Progress",
		"table_assignments": [{"drying_table": _table(0), "coffee_type": "P1", "debes_quantity": 20}]}).insert()
	check("the wet mill assignment takes only the wet mill's 700", batch_bal(batch, wet), 0)
	check("container untouched by it", batch_bal(batch, tank.warehouse), 300)
	other = "CHERRY-E2E-OTHER"  # another day's batch (no stock needed for this check)
	if not frappe.db.exists("Batch", other):
		frappe.get_doc({"doctype": "Batch", "batch_id": other, "item": s.cherry_item}).insert()
	expect_error("anaerobic assignment for another day's batch", lambda: frappe.get_doc({"doctype": "Drying Assignment",
		"batch": other, "start_date": DAY, "drying_status": "In Progress",
		"table_assignments": [{"drying_table": _table(1), "route": "Anaerobic", "coffee_type": "Anaerobic",
			"anaerobic_container": tank.name, "debes_quantity": 15}]}).insert(), "Set the batch to")
	expect_error("container fill after the wet mill was emptied", lambda: anaerobic.fill(tank.name, batch, 10), "Only 0")
	an = frappe.get_doc({"doctype": "Drying Assignment", "batch": batch, "start_date": DAY, "drying_status": "In Progress",
		"table_assignments": [{"drying_table": _table(1), "route": "Anaerobic", "coffee_type": "Anaerobic",
			"anaerobic_container": tank.name, "debes_quantity": 15}]}).insert()
	check("anaerobic assignment empties the container", batch_bal(batch, tank.warehouse), 0)
	check("anaerobic wet parchment on the tables", bal(ana_item, tables) - on_tables, 15 * 1000 / 225, 0.05)
	tank.reload()
	ok("container empty again", flt(tank.cherry_kg) == 0 and not tank.current_batch)
	in_bin = bal(ana_item, ana_bin)
	from upande_coffee.post_harvest.takeoff import _take_off, still_on

	expect_error("a trip checks its bins", lambda: _take_off(an.name, "Anaerobic", 10, "BIN 1 - KL",
		still_on(an)["Anaerobic"]["tables_on"]), "not a Post Harvest bin")
	an = off_tables(an, [("Anaerobic", 30, ana_bin)])
	ok("the last trip submitted the assignment", an.docstatus == 1 and an.drying_status == "Completed")
	check("30 kg Anaerobic parchment in its bin", bal(ana_item, ana_bin) - in_bin, 30)
	return {"batch": batch, "wet_da": wm.name, "tank": tank.name, "ana_bin": ana_bin}


# ── Task 5: weighbridge trips ───────────────────────────────────────────────
P1 = "Coffee Parchment-P1"


def customers():
	estate = frappe.db.get_value("Customer", {"is_internal_customer": 1, "represents_company": "Kaitet Ltd."})
	if estate and estate != "E2E Estate":  # a site has one internal customer per company
		if not frappe.db.exists("Customer", "E2E Grower"):
			frappe.get_doc({"doctype": "Customer", "customer_name": "E2E Grower", "customer_type": "Company"}).insert(
				ignore_mandatory=True)
		return estate, "E2E Grower"
	if not frappe.db.exists("Customer", "E2E Estate"):
		frappe.get_doc({"doctype": "Customer", "customer_name": "E2E Estate", "customer_type": "Company",
			"is_internal_customer": 1, "represents_company": "Kaitet Ltd.",
			"companies": [{"company": "Kaitet Ltd."}]}).insert(ignore_mandatory=True)
	if not frappe.db.exists("Customer", "E2E Grower"):
		frappe.get_doc({"doctype": "Customer", "customer_name": "E2E Grower", "customer_type": "Company"}).insert(
			ignore_mandatory=True)
	return "E2E Estate", "E2E Grower"


def order(customer, number=None, **kw):
	clean = frappe.db.get_single_value("Coffee Settings", "milled_store_warehouse")
	so = frappe.get_doc({"doctype": "Sales Order", "customer": customer, "company": "Kaitet Ltd.",
		"transaction_date": kw.pop("transaction_date", DAY), "delivery_date": DAY,
		"items": [{"item_code": "Coffee Grade AA", "qty": 1, "rate": 1, "warehouse": clean}], **kw})
	so.flags.ignore_mandatory = True
	if number is not False:
		so.custom_outturn_number = number or f"E2E{frappe.generate_hash(length=5)}"
	so.insert()
	from upande_coffee.dev.e2e_stock_flow import mark_submitted
	return mark_submitted(so)


def receipt(item, kg, wh):
	from upande_coffee.stock import apply_coffee_defaults

	se = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "company": "Kaitet Ltd.",
		"items": [{"item_code": item, "qty": kg, "uom": "Kilogram", "t_warehouse": wh, "allow_zero_valuation_rate": 1}]})
	apply_coffee_defaults(se)
	se.insert()
	se.submit()


def intake(so, rows, internal=1):
	doc = frappe.get_doc({"doctype": "Coffee Intake", "sales_order": so.name, "customer": so.customer,
		"is_internal": internal, "posting_date": DAY, "company": "Kaitet Ltd.", "items": rows}).insert()
	doc.submit()
	frappe.message_log = []
	return doc


def t5_trips():
	print("5. weighbridge trips into the dry mill")
	s = frappe.get_single("Coffee Settings")
	s.bag_tare_kg = 0.6
	s.flags.ignore_mandatory = True
	s.save()
	dry = s.dry_mill_warehouse
	estate, grower = customers()
	b = bin_wh("BIN E2E P1")
	receipt(P1, 270, b)
	so = order(estate)
	g = bin_wh("BIN E2E GENERIC")
	receipt(s.parchment_item, 500, g)
	receipt(P1, 100, g)
	expect_error("a bin with ungraded parchment", lambda: intake(so, [{"parchment_type": P1, "source_warehouse": g,
		"bags": 1, "gross_kg": 50.6}]), "no grade in the books")
	expect_error("a bin with none of the type", lambda: intake(so, [{"parchment_type": "Coffee Parchment-P2",
		"source_warehouse": b, "bags": 1, "gross_kg": 50.6}]), "holds no")
	dry0 = bal(P1, dry)
	t1 = intake(so, [{"parchment_type": P1, "source_warehouse": b, "bags": 4, "gross_kg": 202.4}])
	r = t1.items[0]
	check("trip 1 net = 202.4 - 4 x 0.6", r.net_kg, 200)
	check("trip 1 out of the bin", r.book_kg, 200)
	check("bin left", bal(P1, b), 70)
	check("dry mill +200", bal(P1, dry) - dry0, 200)
	t2 = intake(so, [{"parchment_type": P1, "source_warehouse": b, "bags": 2, "gross_kg": 73.2, "empty_bin": 1}])
	r = t2.items[0]
	check("trip 2 net", r.net_kg, 72)
	check("trip 2: the bin gives its 70", r.book_kg, 70)
	check("trip 2 gain", r.gain_loss_kg, 2)
	check("bin empty", bal(P1, b), 0)
	check("dry mill +272", bal(P1, dry) - dry0, 272)
	expect_error("bags heavier than the coffee", lambda: frappe.get_doc({"doctype": "Coffee Intake",
		"sales_order": so.name, "customer": estate, "is_internal": 1, "posting_date": DAY, "company": "Kaitet Ltd.",
		"items": [{"parchment_type": P1, "source_warehouse": b, "bags": 5, "gross_kg": 2.0}]}).insert(), "bags weigh more")
	so.reload()
	ok("order: 2 trips, 272 net, +2", (so.custom_trips, flt(so.custom_net_received_kg), flt(so.custom_gain_loss_kg)) == (2, 272, 2))
	og = order(grower)
	og0 = bal(P1, dry)
	from upande_coffee.dev.e2e_stock_flow import to_mill
	to_mill(intake(og, [{"parchment_type": P1, "bags": 10, "gross_kg": 606}], internal=0))
	check("outgrower: net 600 into the dry mill", bal(P1, dry) - og0, 600)

	os = frappe.get_doc({"doctype": "Outturn Statement", "outturn_type": "Normal", "outturn_number": so.custom_outturn_number,
		"custom_source_sales_order": so.name, "table_cyvh": [{"grade": "Coffee Grade AA", "no_of_bags": 3, "no_of_pockets": 20}]}).insert()
	check("outturn % = clean out / net received", os.outturn_pct, 200 / 272 * 100, 0.01)
	check("outturn mills the net received", os.parchment_weight, 272)

	t2.cancel()
	so.reload()
	check("cancel trip 2: bin back to 70", bal(P1, b), 70)
	ok("order back to 1 trip", so.custom_trips == 1)

	from upande_coffee.weighbridge import handlers

	class Alloc(frappe._dict):
		def db_set(self, *a, **k):
			pass

	alloc = Alloc(sales_order=so.name, posting_date=DAY, ticket=None, name="E2E-ALLOC", rows=[
		frappe._dict(parchment_type=P1, qty_kg=101.2, bags=2, warehouse=b)])
	handlers.InternalIntake.on_submit(alloc)
	made = frappe.get_last_doc("Coffee Intake", filters={"sales_order": so.name, "docstatus": 0})
	r = made.items[0]
	ok("weighbridge allocation: gross 101.2, 2 bags -> net 100", (flt(r.gross_kg), r.bags, flt(r.net_kg)) == (101.2, 2, 100))


# ── Task 6: outturn number ──────────────────────────────────────────────────
def coffee_order(customer, **kw):
	"""An Endebess order, numbered by the live hook (business_unit set in memory:
	the bench has no Business Unit dimension on Sales Order)."""
	clean = frappe.db.get_single_value("Coffee Settings", "milled_store_warehouse")
	so = frappe.get_doc({"doctype": "Sales Order", "customer": customer, "company": "Kaitet Ltd.",
		"transaction_date": kw.pop("transaction_date", DAY), "delivery_date": DAY,
		"items": [{"item_code": "Coffee Grade AA", "qty": 1, "rate": 1, "warehouse": clean}], **kw})
	so.business_unit = "Endebess Coffee"
	so.flags.ignore_mandatory = True
	so.insert()
	return so


def t6_outturn():
	from upande_coffee.post_harvest import outturn
	from upande_coffee.selling_hooks import _harvest_week

	print("6. outturn number: harvest week, lot through the season")
	estate, grower = customers()
	frappe.db.set_single_value("Coffee Settings", "outturn_lot_resets", "Every season")
	day = outturn.oldest_unbooked_day()
	a = coffee_order(estate)
	ok(f"estate order gets the oldest unbooked harvest day ({day})", str(a.custom_harvest_date) == str(day))
	ok(f"its number carries that week ({a.custom_outturn_number})",
		a.custom_outturn_number.startswith(f"{_harvest_week(day):02d}EM"))
	expect_error("outgrower without a harvest date", lambda: coffee_order(grower), "Enter the Harvest Date")
	expect_error("harvest after the order date", lambda: coffee_order(grower, custom_harvest_date=add_days(DAY, 1)),
		"cannot be after")
	w8, w10 = add_days(DAY, -14), add_days(DAY, -1)
	b = coffee_order(grower, custom_harvest_date=w8)
	c = coffee_order(grower, custom_harvest_date=w10)
	ok(f"older harvest keeps its week ({b.custom_outturn_number})", b.custom_outturn_number[:2] == f"{_harvest_week(w8):02d}")
	ok(f"the lot counts on across weeks ({c.custom_outturn_number})",
		int(c.custom_outturn_number[-4:]) == int(b.custom_outturn_number[-4:]) + 1
		and int(b.custom_outturn_number[-4:]) == int(a.custom_outturn_number[-4:]) + 1)
	n = c.custom_outturn_number
	c.custom_harvest_date = add_days(DAY, -20)
	c.save()
	ok("re-saving keeps the number", c.custom_outturn_number == n)
	frappe.db.set_single_value("Coffee Settings", "outturn_lot_resets", "Every week")
	nxt = outturn.next_number(add_days(DAY, 35), add_days(DAY, 35))
	ok(f"Every week: a new week starts at 0001 ({nxt})", nxt.endswith("0001"))
	order(grower, number=nxt, transaction_date=add_days(DAY, -400))  # last season used it already
	nxt2 = outturn.next_number(add_days(DAY, 35), add_days(DAY, 35))
	ok(f"a number an earlier season used is skipped ({nxt2})", nxt2 == nxt[:-4] + "0002")
	frappe.db.set_single_value("Coffee Settings", "outturn_lot_resets", "Every season")
	frappe.set_user("Guest")
	try:
		outturn.preview(DAY)
		refused = False
	except frappe.PermissionError:
		refused = True
	frappe.set_user("Administrator")
	frappe.message_log = []
	ok("Guest cannot preview the next number", refused)


# ── Task 7: read API ────────────────────────────────────────────────────────
def t7_api():
	from upande_coffee.api import post_harvest as api

	print("7. read API")
	o = api.options()
	ok("options: Anaerobic grade with its route", any(g["grade"] == "Anaerobic" and g["route"] == "Anaerobic" for g in o["grades"]))
	ok("options: bag tare", o["bag_tare_kg"] == 0.6)
	ov = api.overview(30)
	for k in ("pipeline", "lots", "tables", "bins", "bookings", "milled", "containers"):
		ok(f"overview has {k}", k in ov)
	today_row = next((r for r in ov["lots"] if r["lot_date"] == str(DAY)), None)
	ok("today's harvest day is listed with its anaerobic debes", bool(today_row) and today_row["anaerobic_debes"] == 15)
	b = {x["warehouse"]: x for x in api.bins()}
	ok("the anaerobic bin holds its 30 kg", flt(b["BIN E2E ANA - KL"]["kg"]) == 30)
	bk = api.bookings()
	mine = [x for x in bk if x.trips]
	ok("bookings show trips, net and outturn %", any(x.net_kg and "outturn_pct" in x for x in mine))
	one = api.booking(mine[0].name)
	ok("booking detail has its weighbridge trips", len(one["receipts"]) >= 1 and "rows" in one["receipts"][0])
	ws = api.workspace_summary()
	ok("workspace summary counts", ws["counts"]["Moisture Reading"] >= 0 and "next_outturn" in ws)
	tr = api.stock_trace(30)
	ok("stock trace", tr["received_kg"] >= 1000)
	hd = api.harvest_day(f"CHERRY-{DAY}")
	ok("harvest day detail lists its assignments", len(hd["assignments"]) >= 2)

	user = "ph.clerk@example.com"
	if not frappe.db.exists("User", user):
		frappe.get_doc({"doctype": "User", "email": user, "first_name": "PH Clerk", "send_welcome_email": 0,
			"roles": [{"role": "Coffee Clerk"}]}).insert(ignore_permissions=True)
	frappe.set_user(user)
	try:
		ok("a Coffee Clerk can read the overview", "pipeline" in api.overview(7))
	finally:
		frappe.set_user("Administrator")
	frappe.set_user("Guest")
	try:
		expect_error("Guest is refused", lambda: api.overview(7), "coffee role")
	except frappe.PermissionError:
		ok("Guest is refused", True)
	finally:
		frappe.set_user("Administrator")


STEPS = [t1_routes, t2_bins, t3_moisture, t4_anaerobic, t5_trips, t6_outturn, t7_api]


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
