# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
#
# Outturn Journey: one booking followed from intake to dispatch on one page.
#
#   booking (Sales Order with an outturn number)
#     -> loads received (Coffee Intakes: bin -> dry mill, or grower -> mill)
#     -> milled (Outturn Statement: parchment used, grades made)
#     -> charges (outgrowers: Delivery Note of milling/handling, then invoice)
#     -> dispatch (outgrowers: clean coffee back to the grower)
#        or sale (estate: allocated buyer's Delivery Note, then invoice)
#
# Every step is the same document the desk uses; this module only reads them
# together and offers the next action, so nothing here bypasses a validation.

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, nowdate

KG = "CASE WHEN i.net_kg > 0 THEN i.net_kg ELSE i.qty_kg END"

STAGES = [
	("booking", "Draft booking"),
	("receiving", "Receiving"),
	("mill", "At the mill"),
	("milled", "Milled"),
	("dispatch", "Dispatching"),
	("done", "Done"),
]


def _rows(v):
	return json.loads(v) if isinstance(v, str) else (v or [])


def _internal():
	from upande_coffee.ownership import internal_customers

	return set(internal_customers())


def _in(names):
	return tuple(names) or ("",)


# ── the list ────────────────────────────────────────────────────────────────


@frappe.whitelist()
def list_journeys(q=None, stage=None, limit=200):
	"""Every booking with where its coffee is now and the next thing to do."""
	frappe.has_permission("Sales Order", "read", throw=True)
	filters = {"docstatus": ["<", 2], "custom_outturn_number": ["is", "set"]}
	or_filters = None
	if q:
		like = f"%{q}%"
		or_filters = {"name": ["like", like], "custom_outturn_number": ["like", like],
			"customer_name": ["like", like], "customer": ["like", like]}
	sos = frappe.get_list("Sales Order", filters=filters, or_filters=or_filters,
		fields=["name", "customer", "customer_name", "custom_outturn_number as outturn", "transaction_date",
			"delivery_date", "docstatus", "custom_expected_parchment_weight_kg as booked_kg"],
		order_by="transaction_date desc, creation desc", limit_page_length=0)
	names = [s.name for s in sos]
	facts = _facts(names)
	internal = _internal()
	out = []
	for s in sos:
		f = facts.get(s.name, {})
		row = {
			"name": s.name, "outturn": s.outturn, "customer": s.customer_name or s.customer,
			"estate": s.customer in internal, "date": s.transaction_date, "due": s.delivery_date,
			"booked_kg": flt(s.booked_kg), "docstatus": s.docstatus,
			"received_kg": f.get("received_kg", 0), "draft_loads": f.get("draft_loads", 0),
			"in_og_bin": f.get("in_og_bin", 0),
			"milled_kg": f.get("milled_kg", 0), "clean_kg": f.get("clean_kg", 0),
			"draft_outturns": f.get("draft_outturns", 0),
			"gone_kg": f.get("gone_kg", 0), "charges": f.get("charges"), "unbilled": f.get("unbilled", 0),
			"allocated": f.get("allocated"), "held_kg": f.get("held_kg", 0),
		}
		row["stage"], row["next"] = _stage(row)
		out.append(row)
	counts = {k: 0 for k, _l in STAGES}
	for r in out:
		counts[r["stage"]] += 1
	if stage:
		out = [r for r in out if r["stage"] == stage]
	return {"issues": setup_issues(), "rows": out[: cint(limit) or 200], "stages": [{"key": k, "label": l, "count": counts[k]} for k, l in STAGES]}


def _facts(names):
	"""Per booking: kg received, loads waiting, milled, clean, dispatched."""
	if not names:
		return {}
	f = {n: {} for n in names}
	for r in frappe.db.sql(f"""select c.sales_order so, c.docstatus ds, count(distinct c.name) n, coalesce(sum({KG}), 0) kg
			from `tabCoffee Intake` c join `tabCoffee Intake Item` i on i.parent = c.name
			where c.sales_order in %s and c.docstatus < 2 group by c.sales_order, c.docstatus""", (_in(names),), as_dict=True):
		if r.ds == 1:
			f[r.so]["received_kg"] = flt(r.kg)
		else:
			f[r.so]["draft_loads"] = cint(r.n)
	og_bin = frappe.db.get_single_value("Coffee Settings", "outgrower_bin_warehouse")
	if og_bin:
		for r in frappe.db.sql(f"""select c.sales_order so, coalesce(sum({KG}), 0) kg
				from `tabCoffee Intake` c join `tabCoffee Intake Item` i on i.parent = c.name
				where c.sales_order in %s and c.docstatus = 1 and c.received_into = %s
				and ifnull(c.mill_stock_entry, '') = '' group by c.sales_order""", (_in(names), og_bin), as_dict=True):
			f[r.so]["in_og_bin"] = flt(r.kg)
	ots = _outturns_of(names)
	allocated = frappe.db.has_column("Outturn Statement", "custom_allocated_customer")
	sub = [o.name for o in ots if o.docstatus == 1]
	gone = _gone_by_outturn(sub)
	unbilled = _unbilled_by_outturn(sub)
	held = _held_by_outturn(sub)
	for o in ots:
		d = f[o.so]
		if o.docstatus == 0:
			d["draft_outturns"] = d.get("draft_outturns", 0) + 1
			continue
		d["milled_kg"] = d.get("milled_kg", 0) + flt(o.parchment_weight)
		d["clean_kg"] = d.get("clean_kg", 0) + flt(o.output_weight)
		d["gone_kg"] = d.get("gone_kg", 0) + gone.get(o.name, 0)
		d["unbilled"] = d.get("unbilled", 0) + unbilled.get(o.name, 0)
		d["held_kg"] = d.get("held_kg", 0) + held.get(o.name, 0)
		if o.linked_delivery_note:
			st = frappe.db.get_value("Delivery Note", o.linked_delivery_note, ["docstatus", "per_billed"], as_dict=True)
			if st and st.docstatus < 2:
				d["charges"] = "Invoiced" if flt(st.per_billed) >= 99.9 else ("Not invoiced" if st.docstatus == 1 else "Draft")
		if allocated:
			c = frappe.db.get_value("Outturn Statement", o.name, "custom_allocated_customer")
			if c:
				d["allocated"] = c
	return f


def _outturns_of(names):
	"""Outturn Statements milling these bookings (normal, or as part of a super outturn)."""
	rows = frappe.db.sql("""select os.name, os.docstatus, os.custom_source_sales_order so, os.outturn_number,
			os.parchment_weight, os.output_weight, os.milling_loss, os.linked_delivery_note, os.outturn_type, os.creation
		from `tabOutturn Statement` os where os.docstatus < 2 and os.custom_source_sales_order in %s""",
		(_in(names),), as_dict=True)
	seen = {(r.name, r.so) for r in rows}
	for r in frappe.db.sql("""select os.name, os.docstatus, oc.sales_order so, os.outturn_number,
			os.parchment_weight, os.output_weight, os.milling_loss, os.linked_delivery_note, os.outturn_type, os.creation
		from `tabOutturn Statement` os join `tabOutturn Component` oc on oc.parent = os.name
		where os.docstatus < 2 and oc.sales_order in %s""", (_in(names),), as_dict=True):
		if (r.name, r.so) not in seen:
			seen.add((r.name, r.so))
			rows.append(r)
	return sorted(rows, key=lambda r: r.creation)


def _gone_by_outturn(outturns):
	"""Clean kg that left on submitted Delivery Notes, per outturn (stock lines only)."""
	if not outturns:
		return {}
	return {r.o: flt(r.kg) for r in frappe.db.sql("""select i.custom_outturn_number o, sum(i.stock_qty) kg
		from `tabDelivery Note Item` i join `tabDelivery Note` d on d.name = i.parent
		join `tabItem` it on it.name = i.item_code
		where d.docstatus = 1 and it.is_stock_item = 1 and i.custom_outturn_number in %s
		group by i.custom_outturn_number""", (_in(outturns),), as_dict=True)}


def _held_by_outturn(outturns):
	"""Clean kg of each outturn's lots still held for buyers on Estate Sales contracts: what the
	submitted Stock Reservation Entries of Sales Orders reserve and no truck has taken yet.
	A lot is batch {outturn}-{grade item}."""
	if not outturns:
		return {}
	from upande_coffee.api.contractapi import lot_outturn

	wanted, out = set(outturns), {}
	for r in frappe.db.sql("""select sbe.batch_no b, sre.item_code i, sum(sbe.qty - sbe.delivered_qty) kg
		from `tabSerial and Batch Entry` sbe join `tabStock Reservation Entry` sre on sre.name = sbe.parent
		where sbe.parenttype = 'Stock Reservation Entry' and sre.docstatus = 1 and sre.voucher_type = 'Sales Order'
			and ifnull(sbe.batch_no, '') != ''
		group by sbe.batch_no, sre.item_code""", as_dict=True):
		o = lot_outturn(r.b, r.i)
		if o in wanted and flt(r.kg) > 0:
			out[o] = out.get(o, 0) + flt(r.kg)
	return out


def _unbilled_by_outturn(outturns):
	"""Submitted stock Delivery Notes of each outturn to a buyer (not back to its own
	grower) that are not yet fully invoiced."""
	if not outturns:
		return {}
	owners = {}
	for r in frappe.db.sql("""select os.name o, so.customer c from `tabOutturn Statement` os
			join `tabSales Order` so on so.name = os.custom_source_sales_order where os.name in %s
		union select oc.parent o, so.customer c from `tabOutturn Component` oc
			join `tabSales Order` so on so.name = oc.sales_order where oc.parent in %s""",
			(_in(outturns), _in(outturns)), as_dict=True):
		owners.setdefault(r.o, set()).add(r.c)
	out = {}
	for r in frappe.db.sql("""select distinct i.custom_outturn_number o, d.name dn, d.customer c
		from `tabDelivery Note Item` i join `tabDelivery Note` d on d.name = i.parent
		join `tabItem` it on it.name = i.item_code
		where d.docstatus = 1 and it.is_stock_item = 1 and d.per_billed < 99.9 and i.custom_outturn_number in %s""",
			(_in(outturns),), as_dict=True):
		if r.c not in owners.get(r.o, set()):
			out[r.o] = out.get(r.o, 0) + 1
	return out


def _stage(r):
	"""(stage key, next step) for a booking row."""
	if r["docstatus"] == 0:
		return "booking", "Submit the booking"
	if r["received_kg"] <= 0:
		return "receiving", ("Submit the waiting load" if r["draft_loads"] else "Receive the first load")
	if r["clean_kg"] <= 0:
		if r["in_og_bin"] > 0:
			return "mill", "Send to the dry mill"
		return "mill", ("Finish the outturn" if r["draft_outturns"] else "Record the outturn")
	left = r["clean_kg"] - r["gone_kg"]
	if r["estate"]:
		# sold as lots on Estate Sales contracts: held lots wait for a truck, unheld kg is still to sell
		if left > 0.5:
			if r.get("held_kg", 0) > 0.5 or r["allocated"]:
				return "dispatch", "Deliver to the buyer"
			return ("dispatch" if r["gone_kg"] > 0.5 else "milled"), "Allocate to a buyer"
		if r.get("unbilled"):
			return "dispatch", "Invoice the sale"
		return "done", "Sold and invoiced"
	if not r["charges"]:
		return "milled", "Bill the charges"
	if left > 0.5:
		return "dispatch", "Dispatch to the grower"
	if r["charges"] != "Invoiced":
		return "dispatch", "Invoice the charges"
	return "done", "Dispatched and invoiced"


# ── one booking ─────────────────────────────────────────────────────────────


@frappe.whitelist()
def get_journey(name):
	from upande_coffee import parchment
	from upande_coffee.api.deliverynoteapi import get_outturn_items

	frappe.has_permission("Sales Order", "read", name, throw=True)
	so = frappe.get_doc("Sales Order", name)
	internal = _internal()
	estate = so.customer in internal
	settings = frappe.get_cached_doc("Coffee Settings")
	og_bin = settings.get("outgrower_bin_warehouse")

	types = [{"type": t.parchment_type, "kg": flt(t.expected_weight_kg), "bags": cint(t.get("expected_bags")),
		"source": t.get("source_warehouse")} for t in (so.get("custom_parchment_types") or [])]

	loads = []
	for c in frappe.get_all("Coffee Intake", filters={"sales_order": name, "docstatus": ["<", 2]},
			fields=["name", "docstatus", "posting_date", "intake_stock_entry", "received_into", "mill_stock_entry",
				"weighbridge_ticket", "owner", "modified"], order_by="posting_date asc, creation asc"):
		items = frappe.get_all("Coffee Intake Item", filters={"parent": c.name},
			fields=["parchment_type", "qty_kg", "net_kg", "bags", "source_warehouse"], order_by="idx")
		c.rows = [{"type": i.parchment_type, "kg": flt(i.net_kg) if flt(i.net_kg) > 0 else flt(i.qty_kg),
			"qty_kg": flt(i.qty_kg), "bags": cint(i.bags), "source": i.source_warehouse} for i in items]
		c.kg = sum(r["kg"] for r in c.rows)
		c.in_og_bin = bool(og_bin and c.docstatus == 1 and c.received_into == og_bin and not c.mill_stock_entry)
		loads.append(c)
	received = sum(c.kg for c in loads if c.docstatus == 1)

	outturns, ot_names = [], []
	for o in _outturns_of([name]):
		doc = frappe.get_doc("Outturn Statement", o.name)
		ot = {"name": doc.name, "docstatus": doc.docstatus, "outturn": doc.outturn_number, "type": doc.outturn_type,
			"parchment_kg": flt(doc.parchment_weight), "clean_kg": flt(doc.output_weight),
			"empty_bags_kg": flt(doc.get("bag_weight")), "input_kg": flt(doc.get("initial_weight")),
			"loss": flt(doc.milling_loss, 1), "comments": doc.comments,
			"grades": [{"grade": g.grade, "short": (g.grade or "").replace("Coffee Grade ", ""), "bags": cint(g.no_of_bags),
				"pockets": flt(g.no_of_pockets), "kg": flt(g.net_weight), "mill_class": g.get("mill_class") or ""}
				for g in doc.table_cyvh],
			"charges_dn": doc.get("linked_delivery_note"),
			"allocated_customer": doc.get("custom_allocated_customer"),
			"allocated_so": doc.get("custom_allocated_sales_order"), "left": []}
		if doc.docstatus == 1:
			ot_names.append(doc.name)
			try:
				ot["left"] = [{"grade": g["grade"], "kg": flt(g["remaining_kg"]), "total": flt(g["total_kg"])}
					for g in get_outturn_items(doc.name, "Delivery Note")]
			except Exception:
				ot["left"] = []
		outturns.append(ot)
	# the Final Quality Analysis Report of each Normal milled outturn (none before the doctype exists)
	qa = {}
	if frappe.db.table_exists("Coffee Quality Analysis"):
		from upande_coffee.api.cuppingapi import reports_for_statements
		qa = reports_for_statements([o["name"] for o in outturns if o["docstatus"] == 1 and o["type"] == "Normal"])
	for o in outturns:
		o["qa"] = qa.get(o["name"])
		o["can_cup"] = bool(o["docstatus"] == 1 and o["type"] == "Normal")
	milled = sum(o["parchment_kg"] for o in outturns if o["docstatus"] == 1)
	clean = sum(o["clean_kg"] for o in outturns if o["docstatus"] == 1)

	notes = _notes(ot_names, {o["charges_dn"] for o in outturns if o["charges_dn"]}, so.customer)
	gone = sum(n["kg"] for n in notes if n["docstatus"] == 1 and n["kind"] != "charges")

	# bins with what they hold of this booking's parchment types, for the load form
	items = sorted({parchment.item_for(t["type"]) for t in types})
	held = {}
	if items:
		for b in frappe.get_all("Bin", filters={"item_code": ["in", items], "actual_qty": ["!=", 0]},
				fields=["warehouse", "item_code", "actual_qty"]):
			held.setdefault(b.warehouse, {})[b.item_code] = flt(b.actual_qty)

	row = {"docstatus": so.docstatus, "received_kg": received, "draft_loads": sum(1 for c in loads if c.docstatus == 0),
		"in_og_bin": sum(c.kg for c in loads if c.in_og_bin), "clean_kg": clean,
		"draft_outturns": sum(1 for o in outturns if o["docstatus"] == 0), "estate": estate,
		"allocated": next((o["allocated_customer"] for o in outturns if o["allocated_customer"]), None),
		"held_kg": sum(_held_by_outturn(ot_names).values()),
		"gone_kg": gone, "charges": next((n["status"] for n in notes if n["kind"] == "charges"), None),
		"unbilled": sum(1 for n in notes if n["kind"] == "sale" and n["docstatus"] == 1 and n["billed"] < 99.9)}
	stage, nxt = _stage(row)

	return {
		"booking": {"name": so.name, "outturn": so.get("custom_outturn_number"), "customer": so.customer,
			"customer_name": so.customer_name, "estate": estate, "docstatus": so.docstatus, "status": so.status,
			"date": so.transaction_date, "due": so.delivery_date,
			"booked_kg": flt(so.get("custom_expected_parchment_weight_kg")),
			"bags": cint(so.get("custom_expected_bags")), "types": types,
			"grower_code": so.get("custom_grower_code")},
		"stage": stage, "next": nxt, "stages": [{"key": k, "label": l} for k, l in STAGES],
		"loads": loads, "received_kg": received, "outgrower_bin": og_bin,
		"outturns": outturns, "milled_kg": milled, "clean_kg": clean, "left_to_mill": max(received - milled, 0),
		"notes": notes, "dispatched_kg": gone, "held_kg": row["held_kg"],
		"bins": _bins(held, settings),
		"held": held, "type_items": {t["type"]: parchment.item_for(t["type"]) for t in types},
		"grades": _grades(), "today": nowdate(), "issues": setup_issues(),
		"can": {"delete_load": bool(frappe.has_permission("Coffee Intake", "delete")),
			"delete_outturn": bool(frappe.has_permission("Outturn Statement", "delete"))},
	}


def _grades():
	"""Clean grade items in the usual milling order (AA, AB, PB, C, ...)."""
	from upande_coffee.upande_coffee.doctype.outturn_statement.outturn_statement import GRADE_ITEM_MAP

	have = set(frappe.get_all("Item", filters={"name": ["like", "Coffee Grade %"], "disabled": 0}, pluck="name"))
	order = [f"Coffee Grade {k}" for k in GRADE_ITEM_MAP]
	return [g for g in order if g in have] + sorted(have - set(order))


def _bins(held, settings):
	"""Where estate parchment can come from: the BIN stores and anywhere holding this coffee,
	never the dry mill or the outgrower stores it is going to."""
	skip = {settings.get("dry_mill_warehouse"), settings.get("outgrower_bin_warehouse"),
		settings.get("milled_store_warehouse"), settings.get("outgrower_clean_warehouse")}
	names = set(held) | set(frappe.get_all("Warehouse", filters={"is_group": 0, "disabled": 0,
		"name": ["like", "BIN %"]}, pluck="name"))
	return sorted(n for n in names if n not in skip)


def _notes(outturns, charges, grower=None):
	"""Delivery Notes of these outturns (charges, dispatch to grower, sale to buyer) with their invoices."""
	names = set(charges)
	if outturns:
		names |= set(frappe.db.sql_list("""select distinct parent from `tabDelivery Note Item`
			where custom_outturn_number in %s""", (_in(outturns),)))
	out = []
	for dn in frappe.get_all("Delivery Note", filters={"name": ["in", list(names) or [""]], "docstatus": ["<", 2]},
			fields=["name", "docstatus", "customer", "customer_name", "posting_date", "grand_total", "currency",
				"per_billed", "status"], order_by="posting_date asc, creation asc"):
		stock = flt(frappe.db.sql("""select coalesce(sum(i.stock_qty), 0) from `tabDelivery Note Item` i
			join `tabItem` it on it.name = i.item_code where i.parent = %s and it.is_stock_item = 1
			and i.custom_outturn_number in %s""", (dn.name, _in(outturns)))[0][0])
		kind = "charges" if dn.name in charges or stock <= 0 else ("dispatch" if dn.customer == grower else "sale")
		invs = frappe.db.sql("""select distinct si.name, si.docstatus, si.outstanding_amount from `tabSales Invoice Item` i
			join `tabSales Invoice` si on si.name = i.parent where i.delivery_note = %s and si.docstatus < 2""",
			dn.name, as_dict=True)
		out.append({"name": dn.name, "docstatus": dn.docstatus, "customer": dn.customer_name or dn.customer,
			"date": dn.posting_date, "kind": kind, "kg": stock, "total": flt(dn.grand_total), "currency": dn.currency,
			"billed": flt(dn.per_billed), "status": "Draft" if dn.docstatus == 0 else ("Sent" if kind == "dispatch" else (
				"Invoiced" if flt(dn.per_billed) >= 99.9 else "Not invoiced")),
			"invoices": [{"name": i.name, "docstatus": i.docstatus, "outstanding": flt(i.outstanding_amount)} for i in invs]})
	return out


# ── booking ─────────────────────────────────────────────────────────────────


@frappe.whitelist(methods=["POST"])
def submit_booking(name):
	from upande_coffee.api.bookingapi import submit_booking as _submit

	frappe.has_permission("Sales Order", "submit", name, throw=True)
	return _submit(name)


# ── loads (Coffee Intakes) ──────────────────────────────────────────────────


@frappe.whitelist(methods=["POST"])
def save_load(sales_order, rows, posting_date=None, name=None, submit=0):
	"""Create or change a load of this booking; submit it to move the stock.

	rows: [{type, qty_kg, source, bags}]. Estate loads need a source bin per
	row; a bin holding less than the load may go below zero."""
	rows = [r for r in _rows(rows) if flt(r.get("qty_kg")) > 0]
	if not rows:
		frappe.throw(_("Enter the kg of at least one parchment type."))
	if name:
		doc = frappe.get_doc("Coffee Intake", name)
		if doc.docstatus != 0:
			frappe.throw(_("{0} is already submitted. Undo it first to change it.").format(name))
		if doc.sales_order != sales_order:
			frappe.throw(_("{0} belongs to booking {1}.").format(name, doc.sales_order))
		doc.check_permission("write")
	else:
		frappe.has_permission("Coffee Intake", "create", throw=True)
		doc = frappe.new_doc("Coffee Intake")
		doc.sales_order = sales_order
	doc.posting_date = posting_date or doc.posting_date or nowdate()
	# change rows in place: a weighed trip keeps its gross, tare and bin-empty figures
	old = list(doc.get("items") or [])
	for i, r in enumerate(rows):
		vals = {"parchment_type": r.get("type"), "qty_kg": flt(r.get("qty_kg")),
			"source_warehouse": r.get("source") or None, "bags": cint(r.get("bags"))}
		if i < len(old):
			old[i].update(vals)
		else:
			doc.append("items", vals)
	if len(old) > len(rows):
		doc.set("items", old[: len(rows)])
	doc.save()
	if cint(submit):
		doc.check_permission("submit")
		doc.submit()
	return {"name": doc.name, "docstatus": doc.docstatus, "stock_entry": doc.get("intake_stock_entry")}


@frappe.whitelist(methods=["POST"])
def submit_load(name):
	doc = frappe.get_doc("Coffee Intake", name)
	doc.check_permission("submit")
	doc.submit()
	return {"name": doc.name, "stock_entry": doc.intake_stock_entry}


@frappe.whitelist(methods=["POST"])
def undo_load(name):
	"""Cancel a received load: its stock goes back where it came from."""
	doc = frappe.get_doc("Coffee Intake", name)
	if doc.docstatus != 1:
		frappe.throw(_("{0} is not submitted.").format(name))
	_block_if_milled(doc.sales_order, doc.name)
	doc.check_permission("cancel")
	doc.cancel()
	return {"name": doc.name}


def _block_if_milled(sales_order, load):
	"""Once milled, the outturn used this coffee: undo the outturn first."""
	og_bin = frappe.db.get_single_value("Coffee Settings", "outgrower_bin_warehouse") or ""
	received = flt(frappe.db.sql(f"""select coalesce(sum({KG}), 0) from `tabCoffee Intake` c
		join `tabCoffee Intake Item` i on i.parent = c.name
		where c.sales_order = %s and c.docstatus = 1 and c.name != %s
		and (ifnull(c.received_into, '') != %s or ifnull(c.mill_stock_entry, '') != '')""",
		(sales_order, load, og_bin))[0][0])
	milled = sum(flt(o.parchment_weight) for o in _outturns_of([sales_order]) if o.docstatus == 1)
	if milled > received + 0.5:
		frappe.throw(_("{0} kg of this booking is already milled; without load {1} only {2} kg would be at the mill. "
			"Undo the outturn first.").format(flt(milled), load, flt(received)))


@frappe.whitelist(methods=["POST"])
def delete_load(name):
	doc = frappe.get_doc("Coffee Intake", name)
	if doc.docstatus != 0:
		frappe.throw(_("Only a waiting (draft) load can be deleted."))
	doc.check_permission("delete")
	frappe.delete_doc("Coffee Intake", name)
	return {"name": name}


@frappe.whitelist(methods=["POST"])
def send_to_mill(intake):
	"""Outgrower bin -> dry mill, one request at a time per load (a double click
	would otherwise post the transfer twice)."""
	from upande_coffee.api.outgrowerapi import send_to_mill as _send

	frappe.db.sql("select name from `tabCoffee Intake` where name = %s for update", intake)
	return _send(intake)


# ── milling (Outturn Statements) ────────────────────────────────────────────


@frappe.whitelist(methods=["POST"])
def save_outturn(sales_order, parchment_kg, grades, comments=None, name=None, submit=0, empty_bags_kg=None):
	"""Record what the mill made from this booking: parchment used and grades.

	parchment_kg is the Received Weight; empty_bags_kg (optional) is the Empty Bags
	Weight, so Input Weight = received - empty bags is what milling loss is measured on.
	grades: [{grade, bags, pockets, mill_class}]. Submit uses the parchment up from the
	dry mill and puts the grades in the clean store."""
	grades = [g for g in _rows(grades) if cint(g.get("bags")) or flt(g.get("pockets"))]
	if not grades:
		frappe.throw(_("Enter the bags or pockets of at least one grade."))
	if flt(parchment_kg) <= 0:
		frappe.throw(_("Enter the parchment kg that went through the mill."))
	if name:
		doc = frappe.get_doc("Outturn Statement", name)
		if doc.docstatus != 0:
			frappe.throw(_("{0} is already submitted. Undo it first to change it.").format(name))
		if doc.get("custom_source_sales_order") != sales_order:
			frappe.throw(_("{0} is not an outturn of booking {1}.").format(name, sales_order))
		doc.check_permission("write")
		doc.set("table_cyvh", [])
	else:
		frappe.has_permission("Outturn Statement", "create", throw=True)
		doc = frappe.new_doc("Outturn Statement")
		doc.outturn_type = "Normal"
		doc.custom_source_sales_order = sales_order
		doc.outturn_number = frappe.db.get_value("Sales Order", sales_order, "custom_outturn_number")
		# an undone outturn keeps its name: the new one amends it (09EM0010-1), as on the desk
		undone = frappe.get_all("Outturn Statement", filters={"outturn_number": doc.outturn_number, "docstatus": 2},
			pluck="name", order_by="creation desc", limit=1)
		if undone and not frappe.db.exists("Outturn Statement", {"amended_from": undone[0]}):
			doc.amended_from = undone[0]
	doc.parchment_weight = flt(parchment_kg)
	if empty_bags_kg is not None and doc.meta.has_field("bag_weight"):
		doc.bag_weight = flt(empty_bags_kg)
		if doc.meta.has_field("initial_weight"):
			doc.initial_weight = flt(doc.parchment_weight - doc.bag_weight, 3)
	doc.comments = comments
	for g in grades:
		doc.append("table_cyvh", {"grade": g["grade"], "no_of_bags": cint(g.get("bags")),
			"no_of_pockets": flt(g.get("pockets")), "mill_class": (g.get("mill_class") or "").strip() or None})
	doc.save()
	if cint(submit):
		doc.check_permission("submit")
		doc.submit()
	return {"name": doc.name, "docstatus": doc.docstatus, "clean_kg": flt(doc.output_weight)}


@frappe.whitelist(methods=["POST"])
def submit_outturn(name):
	doc = frappe.get_doc("Outturn Statement", name)
	doc.check_permission("submit")
	doc.submit()
	return {"name": doc.name}


@frappe.whitelist(methods=["POST"])
def undo_outturn(name):
	"""Cancel a milled outturn: grades leave the clean store, parchment returns to the dry mill."""
	doc = frappe.get_doc("Outturn Statement", name)
	if doc.docstatus != 1:
		frappe.throw(_("{0} is not submitted.").format(name))
	live = frappe.db.sql("""select distinct d.name from `tabDelivery Note` d join `tabDelivery Note Item` i on i.parent = d.name
		where d.docstatus < 2 and i.custom_outturn_number in %s""", ((doc.name, doc.outturn_number or doc.name),))
	if doc.get("linked_delivery_note") and frappe.db.get_value("Delivery Note", doc.linked_delivery_note, "docstatus") in (0, 1):
		live = list(live) + [(doc.linked_delivery_note,)]
	if live:
		frappe.throw(_("Delivery Note {0} is made for this outturn. Undo or delete it first.").format(live[0][0]))
	doc.check_permission("cancel")
	doc.cancel()
	return {"name": doc.name}


@frappe.whitelist(methods=["POST"])
def delete_outturn(name):
	doc = frappe.get_doc("Outturn Statement", name)
	if doc.docstatus != 0:
		frappe.throw(_("Only a draft outturn can be deleted."))
	doc.check_permission("delete")
	frappe.delete_doc("Outturn Statement", name)
	return {"name": name}


# ── accounting stamps (Kaitet Ltd. has no company default cost centre) ─────


def setup_issues():
	"""Coffee Settings gaps that make a step fail on submit, said up front."""
	st = frappe.get_cached_doc("Coffee Settings")
	company = frappe.db.get_value("Warehouse", st.get("dry_mill_warehouse"), "company") if st.get("dry_mill_warehouse") else None
	co = frappe.db.get_value("Company", company, ["cost_center", "stock_adjustment_account"], as_dict=True) if company else None
	co = co or frappe._dict()
	out = []
	if not (st.get("stock_cost_center") or co.cost_center):
		out.append(_("Coffee Settings has no Stock Cost Centre (and {0} has no default): coffee stock moves can fail on submit.").format(company))
	if not (st.get("stock_adjustment_account") or co.stock_adjustment_account):
		out.append(_("Coffee Settings has no Stock Adjustment Account (and {0} has no default): receiving a grower's load can fail.").format(company))
	if not (st.get("milling_cost_center") or st.get("stock_cost_center") or co.cost_center):
		out.append(_("Coffee Settings has no Milling Cost Centre: delivery notes and invoices can't be submitted."))
	return out


def _cost_center(company):
	st = frappe.get_cached_doc("Coffee Settings")
	cc = st.get("milling_cost_center") or st.get("stock_cost_center") or frappe.get_cached_value("Company", company, "cost_center")
	if not cc:
		frappe.throw(_("Set the Milling Cost Centre in Coffee Settings: {0} has no default cost centre for coffee notes and invoices.").format(company))
	return cc


def _booking_dims(sales_order):
	"""(business unit, farm) of a booking."""
	if not sales_order:
		return None, None
	have = [f for f in ("business_unit", "custom_business_unit", "farm", "custom_farm") if frappe.db.has_column("Sales Order", f)]
	v = frappe.db.get_value("Sales Order", sales_order, have, as_dict=True) if have else None
	v = v or frappe._dict()
	return v.get("business_unit") or v.get("custom_business_unit"), v.get("custom_farm") or v.get("farm")


def _booking_of_outturn(outturn):
	return frappe.db.get_value("Outturn Statement", outturn, "custom_source_sales_order") or frappe.db.get_value(
		"Outturn Component", {"parent": outturn}, "sales_order")


def _booking_of_note(doc):
	"""The booking a coffee note or invoice belongs to: a row's order, else its outturn's booking."""
	for row in doc.items:
		so = row.get("against_sales_order") or row.get("sales_order")
		if so and frappe.db.get_value("Sales Order", so, "custom_outturn_number"):
			return so
	for row in doc.items:
		ot = row.get("custom_outturn_number")
		if ot:
			so = frappe.db.get_value("Outturn Statement", ot, "custom_source_sales_order") or frappe.db.get_value(
				"Outturn Component", {"parent": ot}, "sales_order")
			if so:
				return so
	if doc.doctype == "Delivery Note" and doc.name:
		ot = frappe.db.get_value("Outturn Statement", {"linked_delivery_note": doc.name}, "name")
		if ot:
			return _booking_of_outturn(ot)
	dn = next((r.get("delivery_note") for r in doc.items if r.get("delivery_note")), None)
	return _booking_of_note(frappe.get_doc("Delivery Note", dn)) if dn and doc.doctype != "Delivery Note" else None


def _stamp(doc, sales_order=None):
	"""Give a coffee note or invoice the booking's business unit and farm, and a cost
	centre on every row: without them it fails to submit on live (no company defaults,
	business unit mandatory on Sales Invoice)."""
	bu, farm = _booking_dims(sales_order or _booking_of_note(doc))
	cc = _cost_center(doc.company)
	for f, v in (("business_unit", bu), ("custom_business_unit", bu), ("farm", farm), ("custom_farm", farm)):
		if v and doc.meta.has_field(f) and not doc.get(f):
			doc.set(f, v)
	for row in doc.items:
		if not row.get("cost_center"):
			row.cost_center = cc
		for f, v in (("business_unit", bu), ("farm", farm)):
			if v and row.meta.has_field(f) and not row.get(f):
				row.set(f, v)
	return doc


# ── notes and invoices ──────────────────────────────────────────────────────


@frappe.whitelist(methods=["POST"])
def make_note(outturn, kind):
	"""Draft note for an outturn: 'charges' or 'dispatch' (outgrowers), 'sale' (estate)."""
	from upande_coffee.api.outgrowerapi import make_outturn_note

	# one note at a time per outturn: a second click waits, then finds the first draft
	frappe.db.sql("select name from `tabOutturn Statement` where name = %s for update", outturn)
	if kind in ("charges", "dispatch"):
		r = make_outturn_note(outturn, kind)
		dn = frappe.get_doc("Delivery Note", r["name"])
		_stamp(dn, _booking_of_outturn(outturn)).save()
		return r
	if kind == "sale":
		return {"name": _sale_note(outturn)}
	frappe.throw(_("Unknown note type."))


def _sale_note(outturn):
	"""Draft Delivery Note of an estate outturn's clean coffee to the buyer it is allocated to,
	priced and linked from the buyer's Sales Order where it has the grade."""
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	from upande_coffee.api.deliverynoteapi import get_outturn_items
	from upande_coffee.ownership import store_for

	frappe.has_permission("Delivery Note", "create", throw=True)
	doc = frappe.get_doc("Outturn Statement", outturn)
	if doc.docstatus != 1:
		frappe.throw(_("Submit the outturn first."))
	customer, order = doc.get("custom_allocated_customer"), doc.get("custom_allocated_sales_order")
	if not customer:
		frappe.throw(_("Allocate outturn {0} to a buyer first.").format(doc.outturn_number or doc.name))
	draft = frappe.db.sql("""select distinct d.name from `tabDelivery Note` d join `tabDelivery Note Item` i on i.parent = d.name
		where d.docstatus = 0 and i.custom_outturn_number in %s""", ((doc.name, doc.outturn_number or doc.name),))
	if draft:
		frappe.throw(_("Draft Delivery Note {0} already sends this outturn. Submit or delete it first.").format(draft[0][0]))
	so = frappe.get_doc("Sales Order", order) if order else None
	bag_kg = frappe.db.get_single_value("Coffee Settings", "bag_weight_kg") or 60
	dn = frappe.new_doc("Delivery Note")
	company = (so.company if so else None) or frappe.db.get_value("Sales Order", doc.get("custom_source_sales_order"), "company") \
		or frappe.db.get_value("Warehouse", frappe.db.get_single_value("Coffee Settings", "milled_store_warehouse"), "company")
	dn.update({"customer": customer, "company": company,
		"posting_date": nowdate(), "instructions": f"Clean coffee of estate outturn {doc.outturn_number or doc.name}."})
	if so:
		dn.currency = so.currency
		dn.conversion_rate = so.conversion_rate
		dn.selling_price_list = so.selling_price_list
		dn.plc_conversion_rate = so.plc_conversion_rate
		for f in ("business_unit", "custom_business_unit", "custom_farm"):
			if so.get(f) and dn.meta.has_field(f):
				dn.set(f, so.get(f))
	else:
		# no order: bill in the buyer's own account currency, on their price list
		from erpnext.accounts.party import get_party_account_currency

		dn.currency = get_party_account_currency("Customer", customer, dn.company)
		own = frappe.db.get_value("Customer", customer, "default_price_list")
		if not own or frappe.db.get_value("Price List", own, "currency") != dn.currency:
			own = frappe.db.get_value("Price List", {"selling": 1, "enabled": 1, "currency": dn.currency}, "name")
		dn.selling_price_list = own
	short, unpriced = [], []
	for g in get_outturn_items(doc.name, "Delivery Note"):
		owed = flt(g["remaining_kg"])
		if owed <= 0:
			continue
		wh = store_for(g["batch_id"], doc.name)
		held = flt(get_batch_qty(batch_no=g["batch_id"], warehouse=wh)) if g["batch_id"] else flt(
			frappe.db.get_value("Bin", {"item_code": g["base_item_code"], "warehouse": wh}, "actual_qty"))
		kg = min(owed, held)
		if owed - kg > 0.5:
			short.append(f"{g['grade']}: {flt(owed - kg, 1)} kg")
		if kg <= 0:
			continue
		row = {"item_code": g["base_item_code"], "qty": kg, "uom": "Kilogram",
			"custom_outturn_number": doc.name, "custom_no_of_bags": int(kg // bag_kg),
			"custom_no_of_pockets": flt(kg % bag_kg, 2), "batch_no": g["batch_id"],
			"use_serial_batch_fields": 1 if g["batch_id"] else 0, "warehouse": wh,
			"description": f"{g['grade']} - outturn {doc.outturn_number or doc.name}"}
		line = next((i for i in (so.items if so else []) if i.item_code == g["base_item_code"]), None)
		if line and flt(line.conversion_factor) != 1:
			line = None  # ordered in bags or another unit: price it on the note, don't guess
		if line:
			row.update(rate=line.rate, price_list_rate=line.price_list_rate)
			if kg <= flt(line.qty) - flt(line.delivered_qty) + 0.01:
				row.update(against_sales_order=so.name, so_detail=line.name)
		else:
			unpriced.append(g["grade"])
		dn.append("items", row)
	if dn.items:
		_stamp(dn, doc.get("custom_source_sales_order"))
	if not dn.items:
		frappe.throw(_("Nothing left to send on outturn {0}.{1}").format(doc.name,
			(" " + _("Not in the store: {0}.").format(", ".join(short))) if short else ""))
	if short:
		dn.instructions += " Not in the store, left off: " + ", ".join(short) + "."
	dn.insert()
	msgs = []
	if short:
		msgs.append(_("Left off, not in the store: {0}.").format(", ".join(short)))
	if unpriced:
		msgs.append(_("No line on the buyer's order for {0}: check the price on the note.").format(", ".join(unpriced)))
	if msgs:
		frappe.msgprint(" ".join(msgs), indicator="orange")
	return dn.name


@frappe.whitelist(methods=["POST"])
def submit_note(name):
	doc = frappe.get_doc("Delivery Note", name)
	doc.check_permission("submit")
	doc.submit()
	return {"name": doc.name}


@frappe.whitelist(methods=["POST"])
def undo_note(name):
	doc = frappe.get_doc("Delivery Note", name)
	if doc.docstatus == 0:
		doc.check_permission("delete")
		frappe.delete_doc("Delivery Note", name)
		return {"name": name, "deleted": 1}
	inv = frappe.db.sql("""select s.name, s.docstatus from `tabSales Invoice Item` i join `tabSales Invoice` s on s.name = i.parent
			where i.delivery_note = %s and s.docstatus < 2 order by s.docstatus desc limit 1""", name, as_dict=True)
	if inv:
		frappe.throw(_("{0} is invoiced ({1}). Cancel the invoice first.").format(name, inv[0].name) if inv[0].docstatus == 1
			else _("Draft invoice {0} is open for {1}. Delete it first.").format(inv[0].name, name))
	doc.check_permission("cancel")
	# an outturn points at its charges note; let go of it so the note can be cancelled
	# (rolled back with the cancel if that fails)
	for ot in frappe.get_all("Outturn Statement", filters={"linked_delivery_note": name}, pluck="name"):
		frappe.db.set_value("Outturn Statement", ot, "linked_delivery_note", None, update_modified=False)
	doc.cancel()
	return {"name": name}


@frappe.whitelist(methods=["POST"])
def make_invoice(delivery_note, submit=0):
	"""Sales Invoice for a submitted note (draft unless submit=1)."""
	from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice

	if frappe.db.get_value("Delivery Note", delivery_note, "docstatus") != 1:
		frappe.throw(_("Submit {0} before invoicing it.").format(delivery_note))
	draft = frappe.db.sql("""select distinct s.name from `tabSales Invoice Item` i join `tabSales Invoice` s on s.name = i.parent
		where i.delivery_note = %s and s.docstatus = 0""", delivery_note)
	if draft:
		frappe.throw(_("Draft invoice {0} is already open for {1}.").format(draft[0][0], delivery_note))
	frappe.has_permission("Sales Invoice", "create", throw=True)
	si = make_sales_invoice(delivery_note)
	dn = frappe.get_doc("Delivery Note", delivery_note)
	for f in ("business_unit", "custom_business_unit", "farm", "custom_farm"):
		if dn.meta.has_field(f) and dn.get(f) and si.meta.has_field(f) and not si.get(f):
			si.set(f, dn.get(f))
	_stamp(si)
	si.insert()
	unpriced = _unpriced(si)
	if cint(submit) and not unpriced:
		si.check_permission("submit")
		si.submit()
	return {"name": si.name, "docstatus": si.docstatus, "total": flt(si.grand_total), "currency": si.currency,
		"unpriced": unpriced}


def _unpriced(si):
	return [r.item_code for r in si.items if flt(r.rate) <= 0]


def _require_prices(si):
	"""Never submit a coffee invoice with a line at 0: the buyer's price may not be on any order or price list."""
	gaps = _unpriced(si)
	if gaps:
		frappe.throw(_("{0} has no price on: {1}. Open it in the desk, put in the agreed rate per kg, then submit.").format(
			si.name, ", ".join(dict.fromkeys(gaps))))


@frappe.whitelist(methods=["POST"])
def submit_invoice(name):
	doc = frappe.get_doc("Sales Invoice", name)
	doc.check_permission("submit")
	_require_prices(doc)
	doc.submit()
	return {"name": doc.name}
