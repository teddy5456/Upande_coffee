# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""End-to-end check of the coffee stock chain on a dev site.

    bench --site <site> execute upande_coffee.dev.e2e_stock_flow.run

cherry pickup -> wet mill -> (load) drying tables by type -> (remove) bins by
type -> estate intake bins -> dry mill / outgrower intake -> dry mill ->
outturn -> clean grades. Asserts every warehouse balance at each step and
rolls everything back at the end (pass keep=1 to leave the documents).
Needs Coffee Settings filled (incl. Drying Tables Warehouse), the Parchment
Types linked to their items and the 'Harvest Pickup Flow' workflow."""

import frappe
from frappe.model.workflow import apply_workflow
from frappe.utils import flt, today

DAY = today()  # after the opening count; a reconciliation overrides anything dated before it
BLOCK = "BLOCK BLK 1 - KL"


def mark_submitted(so):
	"""Intakes need a submitted booking. Submit it; where the bench lacks what a
	real submit needs (price lists, payment terms), mark it submitted directly --
	the flow under test starts at the intake, not the order."""
	frappe.db.savepoint("so_submit")
	try:
		so.submit()
	except Exception:
		frappe.db.rollback(save_point="so_submit")
		frappe.local.message_log = []
		frappe.db.sql("update `tabSales Order` set docstatus = 1, status = 'To Deliver and Bill' where name = %s", so.name)
		frappe.db.sql("update `tabSales Order Item` set docstatus = 1 where parent = %s", so.name)
		so.reload()
	return so


def to_mill(intake):
	"""A grower's load lands in the outgrower bin when one is set; it reaches the
	dry mill on Send to mill."""
	from upande_coffee.api.outgrowerapi import send_to_mill

	if frappe.db.get_value("Coffee Intake", intake.name, "received_into") and not frappe.db.get_value(
			"Coffee Intake", intake.name, "mill_stock_entry"):
		send_to_mill(intake.name)


def bal(item, wh):
	return flt(frappe.db.get_value("Bin", {"item_code": item, "warehouse": wh}, "actual_qty"))


def batch_bal(batch, wh):
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	return flt(get_batch_qty(batch_no=batch, warehouse=wh))


def check(label, got, want, tol=0.01):
	ok = abs(flt(got) - flt(want)) <= tol
	print(f"  {'ok ' if ok else 'BAD'} {label}: {flt(got, 3)} (want {flt(want, 3)})")
	if not ok:
		raise AssertionError(label)


def expect_error(label, fn, contains):
	try:
		fn()
	except frappe.ValidationError as e:
		msg = str(e)
		if contains.lower() in msg.lower():
			print(f"  ok  {label}: refused ({msg[:90]})")
			frappe.message_log = []
			return
		raise
	raise AssertionError(f"{label}: expected an error containing '{contains}'")


def run(keep=0):
	frappe.set_user("Administrator")
	s = frappe.get_single("Coffee Settings")
	# this flow predates bins-by-type (dev/e2e_post_harvest.py covers those):
	# run it with the Bins table empty, rolled back with everything else
	s.set("post_harvest_bins", [])
	s.flags.ignore_mandatory = True
	s.save()
	# three tables nothing is drying on (a site with real data has coffee on some)
	busy = set(frappe.db.sql_list("""select e.drying_table from `tabDrying Table Entry` e
		join `tabDrying Assignment` da on da.name = e.parent where da.docstatus = 0 and e.debes_quantity > 0"""))
	T = [t for t in frappe.get_all("Drying Table", filters={"status": ["!=", "Under Maintenance"]}, pluck="name",
		order_by="name") if t not in busy][:3]
	tables, wet, dry, clean = s.drying_tables_warehouse, s.wet_mill_warehouse, s.dry_mill_warehouse, s.milled_store_warehouse
	P1, P3, PL, NAT = ("Coffee Parchment-P1", "Coffee Parchment-P3", "Coffee Parchment-PL",
		"Coffee Parchment-Naturals")
	start = {(i, w): bal(i, w) for i in (P1, P3, PL, NAT)
		for w in (tables, dry, "BIN 1 - KL", "BIN 4 - KL", "BIN 6 - KL")}
	start_clean = {g: bal(g, clean) for g in ("Coffee Grade AA", "Coffee Grade AB", "Coffee Grade C")}
	try:
		print("1. pickup: 60 buckets, 900 kg cherry into the wet mill")
		if not frappe.db.exists("Harvester", "E2E-PICKER"):
			frappe.get_doc({"doctype": "Harvester", "harvester_id": "E2E-PICKER",
				"full_name": "E2E Picker"}).insert(ignore_mandatory=True)
		for _ in range(60):
			frappe.get_doc({"doctype": "Harvest Log", "harvester_id": "E2E-PICKER", "block": BLOCK,
				"date": DAY}).insert()
		hp = frappe.get_doc({"doctype": "Harvest Pickup", "date": DAY,
			"block_pickups": [{"block": BLOCK, "bucket_count": 60, "weight_kg": 900}]}).insert()
		for action in ("Submit for Weighing", "Approve Weight", "Receive"):
			hp = apply_workflow(hp, action)
		batch = f"CHERRY-{DAY}"
		check("cherry in wet mill batch", batch_bal(batch, wet), 900)

		print("2. load: 20 debes P1 + 30 Naturals + 10 P-Lite onto the tables")
		da = frappe.get_doc({"doctype": "Drying Assignment", "batch": batch, "start_date": DAY,
			"drying_status": "In Progress", "table_assignments": [
				{"drying_table": T[0], "coffee_type": "P1", "debes_quantity": 20},
				{"drying_table": T[1], "coffee_type": "Naturals", "debes_quantity": 30},
				{"drying_table": T[2], "coffee_type": "P-Lite", "debes_quantity": 10}]}).insert()
		da.reload()
		check("cherry left in batch", batch_bal(batch, wet), 0)
		check("P1 on tables", bal(P1, tables) - start[(P1, tables)], 200)
		check("Naturals on tables", bal(NAT, tables) - start[(NAT, tables)], 30 * 1000 / 225)
		check("PL on tables", bal(PL, tables) - start[(PL, tables)], 10 * 30 / 5.3, 0.05)
		check("initial weight filled", da.total_initial_weight_kg, 200 + 30 * 1000 / 225 + 10 * 30 / 5.3, 0.05)

		print("3. edit: P1 20 -> 25 debes re-posts the load")
		first_load = da.load_stock_entry
		da.table_assignments[0].debes_quantity = 25
		da.table_assignments[0].initial_weight_kg = 0
		da.save()
		da.reload()
		check("old load cancelled", frappe.db.get_value("Stock Entry", first_load, "docstatus"), 2)
		check("P1 on tables", bal(P1, tables) - start[(P1, tables)], 250)
		check("cherry still all on tables", batch_bal(batch, wet), 0)

		print("4. wrong trips are refused")
		from upande_coffee.post_harvest.takeoff import take_off

		expect_error("type never on the tables", lambda: take_off(da.name, "P3", 10, "BIN 6 - KL", []), "no P3")
		expect_error("a table that never held it", lambda: take_off(da.name, "P1", 10, "BIN 6 - KL", [T[1]]),
			"has no P1")
		expect_error("no dry weight", lambda: take_off(da.name, "P1", 0, "BIN 6 - KL", []), "dry kg")

		print("5. trips: dry weights by type into the bins; the last trip closes the batch")
		take_off(da.name, "P1", 100, "BIN 6 - KL", [])  # a partial trip: the tables stay ticked on
		da.reload()
		check("DA open after a partial trip", da.docstatus, 0)
		check("P1 still on tables", bal(P1, tables) - start[(P1, tables)], 250 - 100)
		take_off(da.name, "P1", 20, "BIN 6 - KL", [T[0]])  # empties the P1 table: the rest of the wet goes
		take_off(da.name, "Naturals", 60, "BIN 4 - KL", [T[1]])
		da.reload()
		check("DA open until the last table empties", da.docstatus, 0)
		take_off(da.name, "P-Lite", 30, "BIN 1 - KL", [T[2]])
		da.reload()
		check("last trip submitted the DA", (da.docstatus, da.drying_status), (1, "Completed"))
		for item in (P1, NAT, PL):
			check(f"{item} back to opening on tables", bal(item, tables), start[(item, tables)], 0.05)
		check("P1 into BIN 6", bal(P1, "BIN 6 - KL") - start[(P1, "BIN 6 - KL")], 120)
		check("Naturals into BIN 4", bal(NAT, "BIN 4 - KL") - start[(NAT, "BIN 4 - KL")], 60)
		check("PL into BIN 1", bal(PL, "BIN 1 - KL") - start[(PL, "BIN 1 - KL")], 30)
		trips = da.early_removals
		dry_out, wet_out = sum(flt(r.final_weight_kg) for r in trips), sum(flt(r.wet_kg) for r in trips)
		check("wet taken off = wet loaded", wet_out, da.total_initial_weight_kg, 0.05)
		check("DA total dry kg", da.total_final_weight_kg, 210)
		check("DA yield %", da.yield_percentage, 210 / da.total_initial_weight_kg * 100, 0.01)
		check("DA milling loss kg", da.milling_loss_kg, da.total_initial_weight_kg - 210, 0.01)
		check("yield % (dry out / wet in)", dry_out / wet_out * 100, 210 / da.total_initial_weight_kg * 100, 0.01)

		print("6. estate intake: 5,000 kg P1 from BIN 1 to the dry mill")
		from upande_coffee.dev.e2e_post_harvest import customers

		customer, grower_customer = customers()  # the site's internal customer if it has one
		from upande_coffee.dev.e2e_post_harvest import receipt

		if bal(P1, "BIN 1 - KL") < 5000:  # whatever the site's data holds
			receipt(P1, 5000, "BIN 1 - KL")
			start[(P1, "BIN 1 - KL")] += 5000
		so = frappe.get_doc({"doctype": "Sales Order", "customer": customer, "company": "Kaitet Ltd.",
			"transaction_date": today(), "delivery_date": today(),
			"items": [{"item_code": "Coffee Grade AA", "qty": 1, "rate": 1, "warehouse": clean}]})
		so.flags.ignore_mandatory = True
		so.custom_outturn_number = f"E2E{frappe.generate_hash(length=5)}"  # live stamps {WW}EM{####}
		so.insert()
		mark_submitted(so)
		estate = frappe.get_doc({"doctype": "Coffee Intake", "sales_order": so.name, "customer": customer,
			"is_internal": 1, "posting_date": today(), "company": "Kaitet Ltd.",
			"items": [{"parchment_type": P1, "qty_kg": 5000, "source_warehouse": "BIN 1 - KL"}]}).insert()
		estate.submit()
		check("P1 out of BIN 1", start[(P1, "BIN 1 - KL")] - bal(P1, "BIN 1 - KL"), 5000)
		check("P1 into dry mill", bal(P1, dry) - start[(P1, dry)], 5000)

		print("7. outgrower intake: 800 kg P3 received at the dry mill")
		so2 = frappe.copy_doc(so)
		so2.customer = grower_customer
		so2.custom_outturn_number = f"E2E{frappe.generate_hash(length=5)}"
		so2.insert()
		mark_submitted(so2)
		grower = frappe.get_doc({"doctype": "Coffee Intake", "sales_order": so2.name, "customer": grower_customer,
			"is_internal": 0, "posting_date": today(), "company": "Kaitet Ltd.",
			"items": [{"parchment_type": P3, "qty_kg": 800}]}).insert()
		grower.submit()
		to_mill(grower)
		check("P3 into dry mill", bal(P3, dry) - start[(P3, dry)], 800)

		print("8. outturns: each mills its own parchment type")
		os1 = frappe.get_doc({"doctype": "Outturn Statement", "outturn_type": "Normal",
			"outturn_number": so.custom_outturn_number, "custom_source_sales_order": so.name,
			"table_cyvh": [{"grade": "Coffee Grade AA", "no_of_bags": 30, "no_of_pockets": 20},
				{"grade": "Coffee Grade AB", "no_of_bags": 36, "no_of_pockets": 0}]}).insert()
		check("parchment weight from the intake", os1.parchment_weight, 5000)
		os1.submit()
		check("P1 milled out of the dry mill", bal(P1, dry), start[(P1, dry)])
		check("P3 untouched by the estate outturn", bal(P3, dry) - start[(P3, dry)], 800)
		check("AA into clean store", bal("Coffee Grade AA", clean) - start_clean["Coffee Grade AA"], 1820)
		check("AB into clean store", bal("Coffee Grade AB", clean) - start_clean["Coffee Grade AB"], 2160)
		os2 = frappe.get_doc({"doctype": "Outturn Statement", "outturn_type": "Normal",
			"outturn_number": so2.custom_outturn_number, "custom_source_sales_order": so2.name,
			"table_cyvh": [{"grade": "Coffee Grade C", "no_of_bags": 10, "no_of_pockets": 0}]}).insert()
		os2.submit()
		check("P3 milled out of the dry mill", bal(P3, dry), start[(P3, dry)])
		from upande_coffee.ownership import clean_store_for
		og_store = clean_store_for(os2)  # a grower's grades go to the outgrower clean store once set
		check("C into the grower's clean store", bal("Coffee Grade C", og_store) - (start_clean["Coffee Grade C"] if og_store == clean else 0), 600)

		print("9. dashboard stock stages")
		from upande_coffee.api.dashboardapi import get_stock

		stages = {r["stage"]: r["kg"] for r in get_stock()["stages"]}
		for k, v in stages.items():
			print(f"     {k:22} {v:>12,.1f}")

		print("10. cancel the drying assignment: bins -> tables -> cherry")
		os2.cancel()
		os1.cancel()
		da.reload()
		frappe.get_doc("Coffee Intake", estate.name).cancel()
		da.cancel()
		check("cherry back in the batch", batch_bal(batch, wet), 900)
		check("P1 back to opening in BIN 6", bal(P1, "BIN 6 - KL"), start[(P1, "BIN 6 - KL")])
		check("P1 back to opening on tables", bal(P1, tables), start[(P1, tables)])
		print("\nALL CHECKS PASSED")
	finally:
		if int(keep):
			frappe.db.commit()
			print("kept the test documents")
		else:
			frappe.db.rollback()
			print("rolled back")
