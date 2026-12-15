# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""End-to-end check of the weighbridge movements / pickups / auto-allocation build.

    bench --site webstore.localhost execute upande_coffee.dev.e2e_weighbridge_movements.run
    bench --site webstore.localhost execute upande_coffee.dev.e2e_weighbridge_movements.run --kwargs "{'keep': 1}"

One trip of each kind goes through wb.push as the scale's device user, with trip
links, exactly as the PC sends it. The auto-allocation hook is enqueued after
commit; this script runs those jobs inline once the push has committed, as the
worker would (as Administrator). The coffee office (wb-receiver) allocates two
Tables trips against one Drying Assignment (the first leaves it open, the second
names the emptied table and closes it); the supervisor then runs Bin Movements
(all three views) and Kg per Debe through the report runner.

Everything is committed for real (so the commit-then-enqueue path is the one
tested), then cleaned up in reverse order: allocations/Drying Assignment
cancelled, documents deleted, Coffee Settings and the scale's Trip links put
back. Pass fail=1 to force a failure half-way and watch the restore and cleanup. Pass keep=1 to leave the documents for inspection (the settings are still
restored). Own tickets all start with KWB-E2E.
"""

import json

import frappe
from frappe.utils import flt, now_datetime, today

from upande_sensors.api import weighbridge as wb

SCALE = "KWB"
TAG = "KWB-E2E"
OFFICE = "wb-receiver@upande.local"
SUPERVISOR = "wb.supervisor.test@example.com"
BLOCK = "BLOCK BLK 1 - KL"
CHERRY, TABLES, INTERNAL = "Cherry → wet mill", "Tables → storage bins", "Bins → dry mill"
OUTGROWER, BIN_TO_BIN = "Outgrower parchment in", "Bin → bin"
P1 = "Coffee Parchment-P1"
SRC_BIN, DST_BIN = "BIN 6 - KL", "BIN 1 - KL"  # BIN 6 holds the seeded P1; BIN 1 takes tables and transfers

state = {"tickets": [], "jobs": [], "made": [], "n": 0, "start": None, "week_orders": set(), "existing_week_orders": set()}


def check(label, got, want):
	ok = got == want
	if not ok:
		raise AssertionError(f"{label}: got {got!r}, want {want!r}")


def ok(kind, detail=""):
	print(f"OK {kind}" + (f"  ({detail})" if detail else ""))


def made(doctype, name):
	state["made"].append((doctype, name))


def bin_qty(item, wh):
	return flt(frappe.db.get_value("Bin", {"item_code": item, "warehouse": wh}, "actual_qty"), 3)


# ---------------------------------------------------------------- pushing like the PC
def ticket_item(load_type, first, second, links, party_name="", bags=0):
	state["n"] += 1
	no = f"{TAG}-{frappe.generate_hash(length=4).upper()}{state['n']:02d}"
	state["tickets"].append(no)
	return {"uid": f"{SCALE}:ticket:{no}", "kind": "ticket", "data": {
		"ticket_no": no, "load_type": load_type, "direction": "Incoming" if first > second else "Outgoing",
		"party_type": "Customer" if party_name else "", "party_name": party_name,
		"vehicle": "KDA 123X", "driver": "E2E Driver", "operator": "E2E", "bags": bags, "links": links,
		"first_kg": first, "first_time": None, "first_frame": wb.make_frame_hex(first), "first_manual": 0,
		"second_kg": second, "second_time": None, "second_frame": wb.make_frame_hex(second), "second_manual": 0,
		"net_kg": abs(first - second), "created_at": now_datetime().strftime("%Y-%m-%dT%H:%M:%S"), "simulated": 0}}


def push(device_user, load_type, first, second, links, **kw):
	"""Push one ticket as the device user, commit, then run the enqueued auto-allocation as the worker would."""
	item = ticket_item(load_type, first, second, links, **kw)
	real_enqueue = frappe.enqueue
	frappe.enqueue = lambda path, **k: state["jobs"].append((path, k))
	frappe.set_user(device_user)
	try:
		res = wb.push(SCALE, [item])
		check("push status", res["results"][0]["status"], "created")
		frappe.db.commit()
	finally:
		frappe.enqueue = real_enqueue
		frappe.set_user("Administrator")
	while state["jobs"]:
		path, k = state["jobs"].pop(0)
		check("enqueued after commit", k.get("enqueue_after_commit"), True)
		frappe.get_attr(path)(ticket_name=k["ticket_name"])  # as the worker: runs as Administrator itself
		frappe.db.commit()
	return item["data"]["ticket_no"]


def ticket(name):
	return frappe.db.get_value("Weighbridge Ticket", name, ["allocation_status", "allocation_flag", "allocation_name"],
		as_dict=True)


def allocation_for(t):
	name = frappe.db.get_value("Coffee Weighbridge Allocation", {"ticket": t, "docstatus": ["<", 2]})
	return frappe.get_doc("Coffee Weighbridge Allocation", name) if name else None


def assert_auto(t):
	d = allocation_for(t)
	assert d, f"{t} was not allocated: {ticket(t)}"
	if d.sales_order and frappe.db.get_value("Sales Order", d.sales_order, "custom_estate_week") \
			and d.sales_order not in state["existing_week_orders"]:
		state["week_orders"].add(d.sales_order)  # made by this run: cleaned up even if an assert below fails
	check("auto allocation", (d.docstatus, d.auto_allocated, d.owner), (1, 1, "Administrator"))
	check("ticket status", ticket(t).allocation_status, "Allocated")
	return d


# ---------------------------------------------------------------- reports, as the supervisor
def run_report(name, **filters):
	from frappe.desk.query_report import run

	frappe.set_user(SUPERVISOR)
	try:
		res = run(name, filters={"from_date": today(), "to_date": today(), **filters}, ignore_prepared_report=True)
	finally:
		frappe.set_user("Administrator")
	return res["result"]


def day_row(bin):
	rows = run_report("Bin Movements", view="Daily balance", warehouse=bin)
	return next((r for r in rows if r["bin"] == bin), {})  # no row = nothing in the bin, nothing moved


def block_row():
	return next((r for r in run_report("Kg per Debe by Block") if r["block"] == BLOCK), {})


# ---------------------------------------------------------------- setup
def ensure_users():
	if not frappe.db.exists("User", OFFICE):
		frappe.get_doc({"doctype": "User", "email": OFFICE, "first_name": "WB Receiver", "send_welcome_email": 0,
			"roles": [{"role": "Coffee Receiver"}]}).insert(ignore_permissions=True)
		made("User", OFFICE)
	assert frappe.db.exists("User", SUPERVISOR), f"{SUPERVISOR} is missing (created in Task 7)"


def scale_row():
	return frappe.db.get_value("Weighing Scale", {"parent": "Sensor Settings", "ticket_prefix": SCALE}, "name")


def set_trip_links(value):
	"""Only the one field on the scale's child row, not a save of the whole Sensor Settings."""
	frappe.db.set_value("Weighing Scale", scale_row(), "trip_links", value, update_modified=False)
	frappe.clear_document_cache("Sensor Settings", "Sensor Settings")
	frappe.db.commit()


def receive_into_bin(item, warehouse, kg):
	from upande_coffee.stock import apply_coffee_defaults

	se = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Receipt", "company": "Kaitet Ltd.",
		"items": [{"item_code": item, "qty": kg, "t_warehouse": warehouse, "uom": "Kilogram",
			"allow_zero_valuation_rate": 1, "basic_rate": 0}]})
	apply_coffee_defaults(se)
	se.insert(ignore_permissions=True)
	se.submit()
	made("Stock Entry", se.name)
	return se


def make_pickup(buckets):
	if not frappe.db.exists("Harvester", "WB-E2E-PICKER"):
		frappe.get_doc({"doctype": "Harvester", "harvester_id": "WB-E2E-PICKER", "full_name": "WB E2E Picker"}).insert(
			ignore_mandatory=True)
		made("Harvester", "WB-E2E-PICKER")
	for _i in range(buckets):
		made("Harvest Log", frappe.get_doc({"doctype": "Harvest Log", "harvester_id": "WB-E2E-PICKER", "block": BLOCK,
			"date": today()}).insert().name)
	hp = frappe.get_doc({"doctype": "Harvest Pickup", "date": today(),
		"block_pickups": [{"block": BLOCK, "bucket_count": buckets}]}).insert()
	made("Harvest Pickup", hp.name)
	return hp


def make_da():
	from upande_coffee.upande_coffee.doctype.drying_assignment.drying_assignment import get_available_tables

	batch = frappe.db.get_value("Batch", {"item": frappe.db.get_single_value("Coffee Settings", "cherry_item")})
	table = next(t["name"] for t in get_available_tables() if t["free_debes"] >= 1)
	da = frappe.get_doc({"doctype": "Drying Assignment", "batch": batch, "start_date": today(),
		"drying_status": "In Progress",
		"table_assignments": [{"drying_table": table, "coffee_type": "P1", "debes_quantity": 1}]}).insert()
	made("Drying Assignment", da.name)
	return da


def make_booking(customer):
	so = frappe.get_doc({"doctype": "Sales Order", "customer": customer, "company": "Kaitet Ltd.",
		"transaction_date": today(), "delivery_date": today(),
		"items": [{"item_code": "Coffee Grade AA", "qty": 1, "rate": 1,
			"warehouse": frappe.db.get_single_value("Coffee Settings", "milled_store_warehouse")}]})
	so.flags.ignore_mandatory = True
	so.custom_outturn_number = f"E2E{frappe.generate_hash(length=5)}"
	so.insert()
	so.submit()
	made("Sales Order", so.name)
	return so


def ensure_customer(name, internal=0):
	if not frappe.db.exists("Customer", name):
		doc = {"doctype": "Customer", "customer_name": name, "customer_type": "Company"}
		if internal:
			doc.update(is_internal_customer=1, represents_company="Kaitet Ltd.", companies=[{"company": "Kaitet Ltd."}])
		frappe.get_doc(doc).insert(ignore_mandatory=True)
		made("Customer", name)
	return name


# ---------------------------------------------------------------- cleanup
def _delete(doctype, name):
	if frappe.db.exists(doctype, name):
		frappe.delete_doc(doctype, name, force=1, ignore_permissions=True, delete_permanently=True)


def _wipe_ledgers(doctype, name):
	for dt in ("Stock Ledger Entry", "GL Entry", "Serial and Batch Bundle"):
		if frappe.get_meta(dt).has_field("voucher_no"):
			frappe.db.delete(dt, {"voucher_type": doctype, "voucher_no": name})


def cleanup():
	"""Removes only what this run made: named documents, never a time window."""
	frappe.set_user("Administrator")
	frappe.db.rollback()
	tickets = state["tickets"]
	allocs = frappe.get_all("Coffee Weighbridge Allocation", filters={"ticket": ["in", tickets or [""]]},
		fields=["name", "drying_assignment", "coffee_intake", "stock_entry"])
	# own names, read before any cancel clears the links
	ses = {m[1] for m in state["made"] if m[0] == "Stock Entry"}
	intakes = set()
	das = [m[1] for m in state["made"] if m[0] == "Drying Assignment"]
	for d in allocs:
		if d.stock_entry:
			ses.add(d.stock_entry)
		if d.coffee_intake:
			intakes.add(d.coffee_intake)
			se = frappe.db.get_value("Coffee Intake", d.coffee_intake, "intake_stock_entry")
			if se:
				ses.add(se)
		if d.drying_assignment and d.drying_assignment not in das:
			das.append(d.drying_assignment)
	for name in das:
		if frappe.db.exists("Drying Assignment", name):
			for f in ("linked_repack_entry", "load_stock_entry"):
				v = frappe.db.get_value("Drying Assignment", name, f)
				if v:
					ses.add(v)
			ses.update(frappe.get_all("Drying Early Removal", filters={"parent": name}, pluck="stock_entry"))
	# a Drying Assignment that closed itself is cancelled first, then its allocation
	for name in das:
		if frappe.db.get_value("Drying Assignment", name, "docstatus") == 1:
			frappe.get_doc("Drying Assignment", name).cancel()
	for d in allocs:
		if frappe.db.get_value("Coffee Weighbridge Allocation", d.name, "docstatus") == 1:
			frappe.get_doc("Coffee Weighbridge Allocation", d.name).cancel()
	for d in allocs:
		_delete("Coffee Weighbridge Allocation", d.name)
	for name in intakes:
		_delete("Coffee Intake", name)
	for name in das:
		_delete("Drying Assignment", name)
	for name in ses:
		if frappe.db.get_value("Stock Entry", name, "docstatus") == 1:
			frappe.get_doc("Stock Entry", name).cancel()
	for name in ses:
		_wipe_ledgers("Stock Entry", name)  # scoped to voucher_no = this run's own entry
		_delete("Stock Entry", name)
	# the week order(s) the auto intake created, the outgrower booking, pickups, logs, customer, picker, user
	for name in state["week_orders"]:
		state["made"].append(("Sales Order", name))
	for dt, name in reversed(state["made"]):
		if dt in ("Sales Order", "Harvest Pickup", "Harvest Log", "Customer", "Harvester", "User"):
			if dt == "Sales Order" and frappe.db.get_value(dt, name, "docstatus") == 1:
				frappe.get_doc(dt, name).cancel()
			if dt == "Harvest Pickup" and frappe.db.exists(dt, name):
				frappe.db.set_value(dt, name, "docstatus", 0)
			_delete(dt, name)
	for t in tickets:  # tickets refuse delete_doc (the PC owns them), so the test rows go straight out
		frappe.db.delete("Weighbridge Event", {"ticket": t})
		frappe.db.delete("Weighbridge Ticket", {"name": t})
	frappe.db.commit()


# ---------------------------------------------------------------- the run
def run(keep=0, fail=0):
	from upande_coffee.weighbridge.estate_order import week_key, week_order  # noqa: F401
	from upande_coffee.weighbridge.setup import ensure_load_types

	if not (frappe.conf.developer_mode and str(frappe.local.site).endswith(".localhost")):
		raise RuntimeError("This script posts and deletes real documents: it runs only on a developer-mode "
			f"*.localhost site (this is {frappe.local.site}, developer_mode={frappe.conf.developer_mode}).")
	frappe.set_user("Administrator")
	ensure_load_types()
	assert scale_row(), f"scale {SCALE} not found in Sensor Settings"
	device_user, old_links = frappe.db.get_value("Weighing Scale", scale_row(), ["device_user", "trip_links"])
	old = frappe._dict({k: frappe.db.get_single_value("Coffee Settings", k, cache=False)
		for k in ("estate_customer", "estate_order_item")})
	state["existing_week_orders"] = set(frappe.get_all("Sales Order", filters={"custom_estate_week": ["is", "set"]}, pluck="name"))
	print(f"device user {device_user}; auto-allocation jobs are run inline after commit (workers are not relied on)")
	try:
		ensure_users()
		set_trip_links(1)
		estate = frappe.db.get_value("Customer", {"is_internal_customer": 1, "represents_company": "Kaitet Ltd."}) \
			or ensure_customer("WB Test Estate", 1)
		frappe.db.set_single_value("Coffee Settings", {"estate_customer": estate, "estate_order_item": "Coffee Grade AA"})
		frappe.clear_document_cache("Coffee Settings", "Coffee Settings")
		frappe.db.commit()
		base = {b: day_row(b) for b in (SRC_BIN, DST_BIN)}
		base_block = block_row()
		seed = receive_into_bin(P1, SRC_BIN, 3000)
		da = make_da()
		pk1, pk2 = make_pickup(10), make_pickup(30)
		frappe.db.commit()

		# --- Cherry -> wet mill: pickups go Weighed, kg split by debes
		t = push(device_user, CHERRY, 6000, 2000, {"records": [pk1.name, pk2.name]})  # net 4000
		assert_auto(t)
		pk1.reload()
		pk2.reload()
		check("pickup 1", (pk1.workflow_state, pk1.total_weight_kg, pk1.weighbridge_ticket), ("Weighed", 1000, t))
		check("pickup 2", (pk2.workflow_state, pk2.total_weight_kg), ("Weighed", 3000))
		ok("Cherry", "2 pickups Weighed, 1000 + 3000 kg")

		# --- Tables -> bins: left for the office, then the office allocates against the DA.
		# P1 needs two trips: the first leaves the DA open, the second names the emptied table and closes it.
		t_tab = push(device_user, TABLES, 3200, 2800, {"location": DST_BIN})  # net 400
		t_tab2 = push(device_user, TABLES, 3000, 2700, {"location": DST_BIN})  # net 300
		check("tables left for office", (allocation_for(t_tab), ticket(t_tab).allocation_status, ticket(t_tab).allocation_flag),
			(None, "To Allocate", None))
		frappe.db.commit()
		check("awaiting office", day_row(DST_BIN)["awaiting_office"], flt(base[DST_BIN].get("awaiting_office")) + 2)
		frappe.set_user(OFFICE)
		try:
			d = frappe.get_doc({"doctype": "Coffee Weighbridge Allocation", "ticket": t_tab, "drying_assignment": da.name,
				"rows": [{"coffee_type": "P1", "qty_kg": 400, "warehouse": DST_BIN}]})
			d.insert()
			d.submit()
		finally:
			frappe.set_user("Administrator")
		frappe.db.commit()
		da.reload()
		check("DA open after first trip (no table emptied)", (da.docstatus, len(da.early_removals)), (0, 1))
		frappe.set_user(OFFICE)
		try:
			d2 = frappe.get_doc({"doctype": "Coffee Weighbridge Allocation", "ticket": t_tab2, "drying_assignment": da.name,
				"rows": [{"coffee_type": "P1", "qty_kg": 300, "warehouse": DST_BIN, "emptied_tables": da.table_assignments[0].drying_table}]})
			d2.insert()
			d2.submit()
		finally:
			frappe.set_user("Administrator")
		frappe.db.commit()
		da.reload()
		check("DA closed when its last table emptied", (da.docstatus, da.drying_status, da.completed_drying), (1, "Completed", 1))
		check("both trips on the DA", sorted(flt(r.final_weight_kg) for r in da.early_removals), [300, 400])
		check("one entry per trip", [frappe.db.get_value("Stock Entry", r.stock_entry, "docstatus") for r in da.early_removals], [1, 1])
		check("tables tickets", (ticket(t_tab).allocation_status, ticket(t_tab2).allocation_status), ("Allocated", "Allocated"))
		check("tables allocation by office", (d.owner, d.auto_allocated, d2.owner, d2.auto_allocated), (OFFICE, 0, OFFICE, 0))
		ok("Tables", "left for office; 2 trips allocated; DA stayed open, then closed itself when its last table emptied")

		# --- Bins -> dry mill: auto intake on the weekly estate order, stock out of the bin
		before = bin_qty(P1, DST_BIN)
		t_dm = push(device_user, INTERNAL, 9000, 8600, {"location": DST_BIN})  # net 400
		d = assert_auto(t_dm)
		check("week order", d.sales_order, week_order(today()))
		check("order is the estate week order", bool(frappe.db.get_value("Sales Order", d.sales_order, "custom_estate_week")), True)
		intake = frappe.get_doc("Coffee Intake", d.coffee_intake)
		check("intake", (intake.docstatus, intake.items[0].parchment_type, intake.items[0].source_warehouse),
			(1, P1, DST_BIN))
		check("stock out of bin", bin_qty(P1, DST_BIN), before - 400)
		ok("Bins -> dry mill", f"intake {intake.name} on {d.sales_order}, bin {before} -> {before - 400}")

		# --- Bin -> bin: auto transfer
		src, dst = bin_qty(P1, SRC_BIN), bin_qty(P1, DST_BIN)
		t_bb = push(device_user, BIN_TO_BIN, 3000, 2200, {"location": SRC_BIN, "to_location": DST_BIN})  # net 800
		d = assert_auto(t_bb)
		check("transfer posted", frappe.db.get_value("Stock Entry", d.stock_entry, "docstatus"), 1)
		check("bins moved", (bin_qty(P1, SRC_BIN), bin_qty(P1, DST_BIN)), (src - 800, dst + 800))
		ok("Bin -> bin", f"{SRC_BIN} -{800} / {DST_BIN} +{800}")

		if fail:  # proves the restore and cleanup after a mid-run failure (the outgrower booking is not made yet)
			raise RuntimeError("forced failure (fail=1)")

		# --- Outgrower booking: auto intake on the booked order
		cust = ensure_customer("WB E2E Outgrower")
		so = make_booking(cust)
		t_og = push(device_user, OUTGROWER, 4000, 3000, {"booking": so.name}, party_name=cust)  # net 1000
		d = assert_auto(t_og)
		check("booking", d.sales_order, so.name)
		intake = frappe.get_doc("Coffee Intake", d.coffee_intake)
		check("outgrower intake", (intake.docstatus, flt(intake.items[0].qty_kg)), (1, 1000))
		ok("Outgrower booking", f"intake {intake.name} on {so.name}")

		# --- Not in the list: no links -> stays To Allocate, no flag, no allocation
		stock_before = (bin_qty(P1, SRC_BIN), bin_qty(P1, DST_BIN), frappe.db.count("Coffee Intake"))
		t_nl = push(device_user, INTERNAL, 9000, 8700, {})
		check("not in the list: no stock moved", (bin_qty(P1, SRC_BIN), bin_qty(P1, DST_BIN),
			frappe.db.count("Coffee Intake")), stock_before)
		check("not in the list", (allocation_for(t_nl), ticket(t_nl).allocation_status, ticket(t_nl).allocation_flag),
			(None, "To Allocate", None))
		ok("Not in the list", "stays To Allocate, nothing posted")

		# --- Supervisor reports
		frappe.db.commit()
		now_src, now_dst = day_row(SRC_BIN), day_row(DST_BIN)
		delta = lambda new, old, k: flt(new.get(k)) - flt(old.get(k))  # noqa: E731
		check("src out to bin", delta(now_src, base[SRC_BIN], "out_bin_kg"), 800)
		check("src other (seed)", delta(now_src, base[SRC_BIN], "other_kg"), 3000)
		check("dst in from tables", delta(now_dst, base[DST_BIN], "in_tables_kg"), 700)
		check("dst out to dry mill", delta(now_dst, base[DST_BIN], "out_dry_mill_kg"), 400)
		check("dst in from bin", delta(now_dst, base[DST_BIN], "in_bin_kg"), 800)
		check("dst closing adds up", flt(now_dst["closing_kg"]) - flt(now_dst["opening_kg"]),
			flt(now_dst["in_tables_kg"]) + flt(now_dst["in_bin_kg"]) - flt(now_dst["out_dry_mill_kg"]) - flt(now_dst["out_bin_kg"])
			+ flt(now_dst["other_kg"]))
		check("awaiting office back to base", flt(now_dst["awaiting_office"]), flt(base[DST_BIN].get("awaiting_office")))
		ok("Bin Movements: Daily balance")
		trips = {r["ticket"]: r for r in run_report("Bin Movements", view="Dry mill trips")}
		check("dry mill trip posted", (trips[t_dm]["intake_status"], flt(trips[t_dm]["posted_kg"]), trips[t_dm]["flag"]),
			("posted", 400, ""))
		check("no-links dry mill trip flagged", (trips[t_nl]["intake_status"], trips[t_nl]["flag"]), ("none", "no intake"))
		ok("Bin Movements: Dry mill trips")
		from upande_coffee.stock import apply_coffee_defaults

		manual = frappe.get_doc({"doctype": "Stock Entry", "stock_entry_type": "Material Transfer", "company": "Kaitet Ltd.",
			"items": [{"item_code": P1, "qty": 50, "s_warehouse": SRC_BIN, "t_warehouse": DST_BIN, "uom": "Kilogram",
				"allow_zero_valuation_rate": 1, "basic_rate": 0}]})  # a move with no ticket behind it
		apply_coffee_defaults(manual)
		manual.insert(ignore_permissions=True)
		manual.submit()
		made("Stock Entry", manual.name)
		frappe.db.commit()
		unweighed = {r["voucher_no"] for r in run_report("Bin Movements", view="Unweighed moves")}
		own = {frappe.db.get_value("Coffee Weighbridge Allocation", n, "stock_entry") for n in
			(allocation_for(t_bb).name,)}
		own.add(frappe.db.get_value("Coffee Intake", allocation_for(t_dm).coffee_intake, "intake_stock_entry"))
		check("weighed moves not listed as unweighed", unweighed & own, set())
		check("ticketless transfer listed as unweighed", manual.name in unweighed, True)
		ok("Bin Movements: Unweighed moves")
		blk = block_row()
		check("kg per debe kg", flt(blk["kg"]) - flt(base_block.get("kg")), 4000)
		check("kg per debe debes", flt(blk["debes"]) - flt(base_block.get("debes")), 40)
		ok("Kg per Debe", f"{BLOCK}: +4000 kg over +40 debes = 100 kg/debe on this trip")
		print("ALL OK")
	finally:
		try:
			if keep:
				print("keep=1: documents left. Tickets:", ", ".join(state["tickets"]))
			else:
				cleanup()
				print("cleaned up")
		finally:
			frappe.set_user("Administrator")
			set_trip_links(old_links)
			frappe.db.set_single_value("Coffee Settings", {"estate_customer": old.estate_customer,
				"estate_order_item": old.estate_order_item})
			frappe.clear_document_cache("Coffee Settings", "Coffee Settings")
			frappe.db.commit()
			print(f"restored: Trip links {old_links}, estate_customer {old.estate_customer!r}, "
				f"estate_order_item {old.estate_order_item!r}")
