"""Estate coffee sales with held lots, end to end on a bench site, in ONE transaction, rolled back at the end.

Contract for a USD buyer over lots from two estate outturns -> second round -> truck from both rounds with
permit / vehicle / driver / destination -> submit -> weighbridge ticket "Clean coffee out" allocated as
Coffee Dispatch -> release the rest of one lot -> contract done -> Sales Invoice from the truck keeps the
outturn numbers -> report and dashboard Dispatch tab list the truck -> print format renders.

Run:  cd ~/frappe-v16-bench/sites && LIVE_KES=1 ../env/bin/python ../apps/upande_coffee/upande_coffee/dev/estate_sales_e2e.py
      [site] (default webstore.localhost). LIVE_KES=1 forces the site default currency to KES, like live.
Both estate outturns are fresh copies of the site's first estate outturn, made inside the transaction, so the
run never depends on (or touches) the site's own lots.
"""
import os
import sys
import traceback

import frappe
from frappe.utils import flt, now_datetime, today

SCALE = "KWB"  # the real weighbridge scale prefix on this bench (Sensor Settings -> scales)
AA, AB = "Coffee Grade AA", "Coffee Grade AB"
PERMIT, VEHICLE, DRIVER, DEST = "E2E-8196", "KDB 196Z", "Justus Mutai", "NKG Ruiru"

results = []


def check(name, ok, info=""):
	results.append((name, bool(ok)))
	print(("PASS " if ok else "FAIL ") + name + (f"  [{info}]" if info != "" else ""))


def expect_error(name, fn, *needles):
	sp = "sp_" + frappe.generate_hash(length=6)
	frappe.db.savepoint(sp)
	try:
		fn()
	except Exception as e:
		frappe.db.rollback(save_point=sp)
		frappe.local.message_log = []
		msg = str(e)
		check(name, all(n.lower() in msg.lower() for n in needles), msg[:200])
		return
	frappe.db.rollback(save_point=sp)
	check(name, False, "no error raised")


made = {}  # doctype -> [names] this run created; all must be gone after the rollback


def track(doctype, *names):
	made.setdefault(doctype, []).extend(n for n in names if n)


def push_ticket(first, second, party):
	first, second = round(first), round(second)  # the scale reads whole kg
	no = f"{SCALE}-E2E" + frappe.generate_hash(length=4).upper()
	res = wb.push(SCALE, [{"uid": f"{SCALE}:ticket:{no}", "kind": "ticket", "data": {
		"ticket_no": no, "load_type": "Clean coffee out", "direction": "Outgoing",
		"party_type": "Customer", "party_name": party, "vehicle": VEHICLE, "driver": DRIVER, "operator": "E2E",
		"first_kg": first, "first_time": None, "first_frame": wb.make_frame_hex(first), "first_manual": 0,
		"second_kg": second, "second_time": None, "second_frame": wb.make_frame_hex(second), "second_manual": 0,
		"net_kg": abs(first - second), "created_at": now_datetime().strftime("%Y-%m-%dT%H:%M:%S"), "simulated": 0}}])
	assert res["results"][0]["status"] == "created", res
	return frappe.db.get_value("Weighbridge Ticket", {"ticket_no": no}, "name") or no


if __name__ == "__main__":
	SITE = sys.argv[1] if len(sys.argv) > 1 else "webstore.localhost"
	frappe.init(site=SITE, sites_path=os.path.expanduser("~/frappe-v16-bench/sites"))
	frappe.connect()
	frappe.flags.mute_emails = True

	from upande_sensors.api import weighbridge as wb  # noqa: E402 (needs the site)

	# ── who does it: a real Coffee Harvest Manager ─────────────────────────────
	coffee_user = frappe.db.sql("""select u.name from tabUser u join `tabHas Role` r on r.parent = u.name
		where r.role = 'Coffee Harvest Manager' and u.enabled = 1 and u.name like '%%endebesscoffee%%' order by u.name limit 1""")
	coffee_user = coffee_user[0][0] if coffee_user else None
	if not coffee_user:
		sys.exit("no enabled Coffee Harvest Manager user on this site")
	print("coffee user:", coffee_user)

	from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice

	from upande_coffee.api import contractapi, journeyapi
	from upande_coffee.api.dashboardapi import get_dispatch
	from upande_coffee.tests.test_coffee_contracts import make_lot, outturn_room, second_estate_outturn
	from upande_coffee.upande_coffee.report.coffee_dispatch_summary import coffee_dispatch_summary as rpt

	live_kes = bool(os.environ.get("LIVE_KES"))
	if live_kes:
		frappe.db.set_default("currency", "KES")
		frappe.db.set_single_value("Global Defaults", "default_currency", "KES")
		frappe.defaults._clear_cache("__default")
	print("site default currency:", frappe.db.get_default("currency"), "(forced to KES, like live)" if live_kes else "(bench as is)")

	try:
		# ══ SETUP (Administrator, rolled back) ═════════════════════════════════
		settings = frappe.get_cached_doc("Coffee Settings")
		store, bag_kg = settings.milled_store_warehouse, flt(settings.bag_weight_kg) or 60
		company = frappe.db.get_value("Warehouse", store, "company")
		company_currency = frappe.get_cached_value("Company", company, "default_currency")
		ot1, ot2 = second_estate_outturn(), second_estate_outturn()
		track("Outturn Statement", ot1, ot2)
		outturn_room(ot1, AA, 600)
		outturn_room(ot2, AB, 400)
		se_before = set(frappe.get_all("Stock Entry", pluck="name"))
		lot1, lot2 = make_lot(ot1, AA, 600), make_lot(ot2, AB, 400)
		track("Batch", lot1, lot2)
		track("Stock Entry", *(set(frappe.get_all("Stock Entry", pluck="name")) - se_before))
		usd_account = frappe.db.get_value("Account", {"company": company, "account_type": "Receivable", "is_group": 0,
			"account_currency": "USD"}, "name")
		buyer = "E2E Estate Buyer USD"
		frappe.get_doc({"doctype": "Customer", "customer_name": buyer, "customer_type": "Company", "default_currency": "USD",
			"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
			"territory": frappe.db.get_value("Territory", {"is_group": 0}, "name"),
			"default_price_list": frappe.db.get_value("Price List", {"selling": 1, "currency": "USD", "enabled": 1}, "name")
				or frappe.db.get_value("Price List", {"selling": 1, "enabled": 1}, "name"),
			"accounts": [{"company": company, "account": usd_account}]}).insert(ignore_permissions=True)
		track("Customer", buyer)
		print(f"setup: outturns {ot1} ({lot1} 600 kg), {ot2} ({lot2} 400 kg); buyer {buyer} on {usd_account}")

		# ══ CONTRACT: round 1 ══════════════════════════════════════════════════
		print("\n== Contract")
		frappe.set_user(coffee_user)
		lots = {l["batch"]: l for l in contractapi.estate_lots()}
		check("C1 both outturns' lots listed as estate lots, all free",
			all(b in lots and lots[b]["free_kg"] == kg and lots[b]["held_kg"] == 0 for b, kg in ((lot1, 600), (lot2, 400))),
			{b: (lots[b]["outturn"], lots[b]["free_kg"]) for b in (lot1, lot2) if b in lots})
		ref = contractapi.next_contract_ref(buyer)
		# first 4 letters of "E2E Estate Buyer USD" = EEES; the buyer's first contract this season = -1
		check("C2 contract reference proposed for the buyer", ref.startswith("EEES-") and ref.endswith("-1"), ref)
		track("contract", ref)
		so1 = contractapi.allocate(buyer, ref, {AA: 4.5}, [{"batch": lot1, "kg": 300}])
		track("Sales Order", so1)
		d1 = frappe.get_doc("Sales Order", so1)
		check("C3 round 1 = submitted contract order, one row per lot, price per kg as entered",
			(d1.docstatus, d1.custom_coffee_sale, d1.custom_coffee_contract, [(i.item_code, i.qty, i.rate) for i in d1.items])
			== (1, 1, ref, [(AA, 300, 4.5)]))
		check("C4 order in the buyer's USD at the USD rate, whatever the site default",
			d1.currency == "USD" and (d1.conversion_rate == 1 if company_currency == "USD" else d1.conversion_rate > 1),
			f"{d1.currency} @ {d1.conversion_rate}, company {company_currency}, default {frappe.db.get_default('currency')}")
		check("C5 order is Endebess, no header outturn, no service rows",
			d1.get("business_unit") == "Endebess Coffee" and not d1.get("custom_outturn_number") and len(d1.items) == 1)
		sre1 = frappe.get_all("Stock Reservation Entry", filters={"voucher_no": so1, "docstatus": 1}, pluck="name")
		track("Stock Reservation Entry", *sre1)
		check("C6 lot held by a reservation of exactly its batch",
			[(e.batch_no, e.qty) for n in sre1 for e in frappe.get_doc("Stock Reservation Entry", n).sb_entries] == [(lot1, 300)])

		# ══ CONTRACT: round 2 (same contract, new order) ═══════════════════════
		so2 = contractapi.allocate(buyer, ref, {AA: 4.5, AB: 4.0}, [{"batch": lot1, "kg": 200}, {"batch": lot2, "kg": 400}])
		track("Sales Order", so2)
		track("Stock Reservation Entry", *frappe.get_all("Stock Reservation Entry", filters={"voucher_no": so2}, pluck="name"))
		d2 = frappe.get_doc("Sales Order", so2)
		check("C7 round 2 is a new order on the same contract", so2 != so1 and d2.custom_coffee_contract == ref and d2.docstatus == 1,
			f"{so1}, {so2}")
		expect_error("C8 allocating more than is free refused, lot named",
			lambda: contractapi.allocate(buyer, ref, {AA: 4.5}, [{"batch": lot1, "kg": 150}]), lot1, "100")
		bc = [c for c in contractapi.buyer_contracts(buyer) if c["contract"] == ref]
		check("C9 buyer's contracts: one contract, two orders, USD",
			len(bc) == 1 and bc[0]["orders"] == [so1, so2] and bc[0]["currency"] == "USD", bc)
		lots = {l["batch"]: l for l in contractapi.estate_lots()}
		check("C10 estate lots show what is held and for whom",
			(lots[lot1]["held_kg"], lots[lot1]["free_kg"], lots[lot2]["free_kg"]) == (500, 100, 0)
			and {h["contract"] for h in lots[lot1]["held_for"]} == {ref} and lots[lot1]["held_for"][0]["customer"] == buyer)
		held = journeyapi._held_by_outturn([ot1, ot2])
		check("J1 journey sees the held lots (outturn waits for a truck)", held == {ot1: 500, ot2: 400}, held)

		r1 = d1.items[0].name
		r2a = next(i.name for i in d2.items if i.item_code == AA)
		r2b = next(i.name for i in d2.items if i.item_code == AB)

		# ══ TRUCK from both rounds ═════════════════════════════════════════════
		print("\n== Truck")
		expect_error("T1 truck over what is held refused, lot named",
			lambda: contractapi.load_truck(ref, [{"so_detail": r1, "bags": 6, "pockets": 0}], PERMIT, VEHICLE, DRIVER, DEST), lot1)
		expect_error("T2 pockets of a full bag refused",
			lambda: contractapi.load_truck(ref, [{"so_detail": r1, "bags": 1, "pockets": bag_kg}], PERMIT, VEHICLE, DRIVER, DEST), "pockets")
		lines = [{"so_detail": r1, "bags": 5, "pockets": 0},       # 300 kg, all of round 1
			{"so_detail": r2a, "bags": 2, "pockets": 30},          # 150 of round 2's 200 kg of the same lot
			{"so_detail": r2b, "bags": 6, "pockets": 40}]          # 400 kg, all of lot 2
		truck_kg = 300 + 150 + 400
		dn_name = contractapi.load_truck(ref, lines, PERMIT, VEHICLE, DRIVER, DEST)
		track("Delivery Note", dn_name)
		dn = frappe.get_doc("Delivery Note", dn_name)
		print("   DN", dn.name, dn.currency, [(i.item_code, i.qty, i.batch_no, i.custom_outturn_number, i.against_sales_order) for i in dn.items])
		check("T3 draft truck from both rounds, each line on its lot's batch and outturn",
			dn.docstatus == 0 and sorted((i.so_detail, i.batch_no, i.custom_outturn_number, i.qty) for i in dn.items)
			== sorted([(r1, lot1, ot1, 300), (r2a, lot1, ot1, 150), (r2b, lot2, ot2, 400)]))
		check("T4 bags and pockets kept per line",
			sorted((i.custom_no_of_bags, i.custom_no_of_pockets) for i in dn.items) == [(2, 30), (5, 0), (6, 40)])
		check("T5 permit / vehicle / driver / destination on the note",
			(dn.custom_dispatch_permit, dn.vehicle_no, dn.driver_name, dn.custom_dispatch_destination) == (PERMIT, VEHICLE, DRIVER, DEST))
		check("T6 truck in the contract's USD at its rate", dn.currency == "USD" and dn.conversion_rate == d1.conversion_rate,
			f"{dn.currency} @ {dn.conversion_rate}")
		check("T7 lines linked to both orders", {i.against_sales_order for i in dn.items} == {so1, so2})
		expect_error("T8 second draft truck for the same lot refused",
			lambda: contractapi.load_truck(ref, [{"so_detail": r2a, "bags": 0, "pockets": 50}], PERMIT, VEHICLE, DRIVER, DEST), "draft")
		dn.reload()
		dn.submit()  # as the harvest manager
		check("T9 truck submitted by the harvest manager", frappe.db.get_value("Delivery Note", dn.name, "docstatus") == 1,
			frappe.db.get_value("Delivery Note", dn.name, "modified_by"))
		track("Serial and Batch Bundle", *[i.serial_and_batch_bundle for i in dn.items])
		st = contractapi.contract_status(ref)
		left = {l["so_detail"]: (l["dispatched_kg"], l["left_kg"]) for l in st["lots"]}
		check("T10 contract status after the truck", left == {r1: (300, 0), r2a: (150, 50), r2b: (400, 0)} and not st["done"], left)
		held = journeyapi._held_by_outturn([ot1, ot2])
		check("J2 journey holds only what the truck left", held == {ot1: 50}, held)

		# ══ WEIGHBRIDGE ════════════════════════════════════════════════════════
		print("\n== Weighbridge")
		frappe.set_user("Administrator")  # the scale's push (the device user's job)
		ticket = push_ticket(9000, 9000 + truck_kg + 4, buyer)
		track("Weighbridge Ticket", ticket)
		frappe.set_user(coffee_user)
		a = frappe.get_doc({"doctype": "Coffee Weighbridge Allocation", "ticket": ticket, "rows": [],
			"handler": "Coffee Dispatch", "delivery_note": dn.name})
		a.insert()
		a.submit()
		track("Coffee Weighbridge Allocation", a.name)
		check("W1 ticket 'Clean coffee out' allocated as Coffee Dispatch, truck stamped",
			frappe.db.get_value("Delivery Note", dn.name, "weighbridge_ticket") == ticket and a.handler == "Coffee Dispatch",
			f"ticket {ticket}, allocation {a.name}")
		check("W2 ticket marked Allocated", frappe.db.get_value("Weighbridge Ticket", ticket, "allocation_status") == "Allocated")

		# ══ RELEASE the rest of one lot -> contract done ═══════════════════════
		print("\n== Release")
		expect_error("L1 releasing more than is left refused", lambda: contractapi.release_lot(r2a, 60), lot1)
		st = contractapi.release_lot(r2a)
		lot = next(l for l in st["lots"] if l["so_detail"] == r2a)
		check("L2 rest of the lot released: 150 dispatched, 50 released, 0 left",
			(lot["dispatched_kg"], lot["released_kg"], lot["left_kg"]) == (150, 50, 0), lot)
		held = journeyapi._held_by_outturn([ot1, ot2])
		check("J3 nothing held once released (unsold kg back to 'Allocate to a buyer')", held == {}, held)
		check("L3 contract done", st["done"], st["grades"])
		check("L4 contract value by grade = dispatched kg x price",
			sorted((g["grade"].split()[-1], g["kg"], g["value"]) for g in st["grades"]) == [("AA", 450, 2025), ("AB", 400, 1600)],
			[(g["grade"], g["kg"], g["value"]) for g in st["grades"]])
		free = {l["batch"]: l for l in contractapi.estate_lots()}
		check("L5 released kg free for others, lot 2 gone from the store",
			lot1 in free and (free[lot1]["in_store_kg"], free[lot1]["held_kg"], free[lot1]["free_kg"]) == (150, 0, 150)
			and lot2 not in free, (free.get(lot1) or {}).get("free_kg"))
		check("L6 orders stay open until the truck is invoiced",
			all(frappe.db.get_value("Sales Order", o, "status") != "Closed" for o in (so1, so2)),
			[frappe.db.get_value("Sales Order", o, "status") for o in (so1, so2)])

		# ══ SALES INVOICE from the truck (accounts: Administrator) ═════════════
		print("\n== Invoice")
		frappe.set_user("Administrator")  # Coffee Harvest Manager has no Sales Invoice access
		si = make_sales_invoice(dn.name)
		si.insert()
		track("Sales Invoice", si.name)
		si.submit()
		print("   SI", si.name, si.currency, si.grand_total, [(i.item_code, i.qty, i.custom_outturn_number) for i in si.items])
		check("I1 invoice keeps each line's outturn number",
			sorted((i.item_code, i.qty, i.custom_outturn_number) for i in si.items)
			== sorted([(AA, 300, ot1), (AA, 150, ot1), (AB, 400, ot2)]))
		check("I2 invoice in USD for dispatched kg x price", si.currency == "USD" and abs(flt(si.net_total) - 3625) < 0.01,
			f"{si.currency} {si.net_total}")
		check("I3 invoice submitted", si.docstatus == 1)

		# ══ REPORT + DASHBOARD + PRINT ═════════════════════════════════════════
		print("\n== Report, dashboard, print")
		frappe.set_user(coffee_user)
		_c, data, *_ = rpt.execute({"from_date": today(), "to_date": today()})
		mine = [d for d in data if d["delivery_note"] == dn.name]
		for d in mine:
			print("   ", d["delivery_note"], d["outturn_number"], d["source"], d["grade"], d.get("bags"), d["kgs"], d["customer"])
		check("P1 Coffee Dispatch Summary lists the truck as Endebess", mine and all(d["source"] == "Endebess" for d in mine))
		check("P2 report kg and outturns = the truck's",
			abs(sum(flt(d["kgs"]) for d in mine) - truck_kg) < 0.01 and {d["outturn_number"] for d in mine} == {ot1, ot2},
			f"{sum(flt(d['kgs']) for d in mine)} kg")
		dash = get_dispatch(today(), today())
		row = next((x for x in dash["dispatches"] if x.get("name") == dn.name), None)
		check("P3 dashboard Dispatch tab lists the truck with its kg and ticket",
			row and abs(flt(row["total_qty"]) - truck_kg) < 0.01 and row["weighbridge_ticket"] == ticket, row and row["total_qty"])
		html = frappe.get_print("Delivery Note", dn.name, print_format="Coffee Dispatch Note")
		missing = [s for s in ("COFFEE DISPATCH NOTE", ot1, ot2, PERMIT, VEHICLE, DRIVER, DEST, "850") if s not in html]
		check("P4 Coffee Dispatch Note prints outturns, permit, truck, destination and total", not missing, missing or f"{len(html)} chars")
	except Exception:
		traceback.print_exc()
		check("script ran to the end", False)
	finally:
		frappe.set_user("Administrator")
		frappe.db.rollback()
		frappe.defaults._clear_cache("__default")
		frappe.clear_cache()
		print("\nrolled back; site default currency back to", frappe.db.get_default("currency"))
		left = []
		for dt, names in made.items():
			if dt == "contract":
				left += [f"contract {n}" for n in names if frappe.db.exists("Sales Order", {"custom_coffee_contract": n})]
			else:
				left += [f"{dt} {n}" for n in names if frappe.db.exists(dt, n)]
		print(f"{sum(ok for _n, ok in results)}/{len(results)} checks passed")
		print("test documents left:", ", ".join(left) if left else "none")
