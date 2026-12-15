# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Estate coffee sales contracts: hold clean lots for a buyer, load trucks against them.

A contract is a buyer + a reference (`custom_coffee_contract`) shared by one or more
contract Sales Orders (`custom_coffee_sale`), one per allocation round. Each order row is
one lot (a batch `{outturn}-{grade item code}` in the estate clean store); the lot is held
by a submitted Stock Reservation Entry on that row reserving exactly that batch. The row
carries no lot field: the lot is read back from its reservation (`row_lot`)."""

import re

import frappe
from frappe import _
from frappe.query_builder.functions import Sum
from frappe.utils import flt, getdate, nowdate

from upande_coffee.ownership import internal_customers, outturn_owners

BUSINESS_UNIT = "Endebess Coffee"
PRECISION = 3


def lot_outturn(batch, item_code):
	"""The outturn a lot belongs to, read from its batch name ({outturn}-{grade item code}).
	Item codes contain spaces and have no fixed prefix, so the item code is cut off the end, never the name split."""
	return batch.rsplit("-" + item_code, 1)[0]


def _store():
	return frappe.get_cached_doc("Coffee Settings").milled_store_warehouse


def _is_estate(outturn, internal, cache):
	"""Is this outturn the estate's own coffee (cached per call)."""
	if outturn not in cache:
		cache[outturn] = bool(frappe.db.exists("Outturn Statement", {"name": outturn, "docstatus": 1})) and (
			"estate" in outturn_owners(frappe.get_doc("Outturn Statement", outturn), internal))
	return cache[outturn]


# A locking read returns the latest committed rows even under REPEATABLE-READ, whose plain
# SELECTs keep reading the snapshot taken at the transaction's first read: allocate must see
# a hold another user committed while it waited on the Batch lock. (MariaDB >= 11.6 with
# innodb_snapshot_isolation raises "Record has changed since last read" instead; allocate turns
# that into a refusal naming the lots.)
LOCKING_READ = " lock in share mode"


def _in_store(store, batches=None, lock=False):
	"""{batch: (item_code, kg)} of batched stock in the store (only batches with stock > 0).
	lock: read the latest committed stock (locking read), as allocate needs."""
	cond, args = "", [store]
	if batches is not None:
		if not batches:
			return {}
		cond = " and coalesce(sbe.batch_no, sle.batch_no) in %s"
		args.append(tuple(batches))
	rows = frappe.db.sql(f"""
		select coalesce(sbe.batch_no, sle.batch_no) batch, sle.item_code, sum(coalesce(sbe.qty, sle.actual_qty)) kg
		from `tabStock Ledger Entry` sle
		left join `tabSerial and Batch Entry` sbe on sbe.parent = sle.serial_and_batch_bundle
		where sle.warehouse = %s and sle.is_cancelled = 0
			and coalesce(sbe.batch_no, sle.batch_no) is not null and coalesce(sbe.batch_no, sle.batch_no) != ''{cond}
		group by coalesce(sbe.batch_no, sle.batch_no), sle.item_code{LOCKING_READ if lock else ""}""", args, as_dict=True)
	return {r.batch: (r.item_code, flt(r.kg, PRECISION)) for r in rows if flt(r.kg, PRECISION) > 0}


def _holds(store, batches, lock=False):
	"""{batch: [{"contract", "customer", "sales_order", "kg"}]}: what submitted (not cancelled) Stock
	Reservation Entries still hold of each batch in the store (qty - delivered_qty of each sb_entries row).
	lock: read the latest committed holds (locking read), as allocate needs."""
	if not batches:
		return {}
	rows = frappe.db.sql(f"""
		select sbe.batch_no, sre.voucher_type, sre.voucher_no, sum(sbe.qty - sbe.delivered_qty) kg
		from `tabSerial and Batch Entry` sbe
		join `tabStock Reservation Entry` sre on sbe.parent = sre.name
		where sbe.parenttype = 'Stock Reservation Entry' and sre.docstatus = 1 and sre.warehouse = %s
			and sbe.batch_no in %s
		group by sbe.batch_no, sre.voucher_type, sre.voucher_no{LOCKING_READ if lock else ""}""",
		(store, tuple(batches)), as_dict=True)
	orders = {r.voucher_no for r in rows if r.voucher_type == "Sales Order"}
	so = {o.name: o for o in frappe.get_all("Sales Order", filters={"name": ["in", list(orders)]},
		fields=["name", "customer", "custom_coffee_contract"])} if orders else {}
	out = {}
	for r in rows:
		kg = flt(r.kg, PRECISION)
		if kg <= 0:
			continue
		o = so.get(r.voucher_no) or frappe._dict()
		out.setdefault(r.batch_no, []).append({"contract": o.get("custom_coffee_contract"), "customer": o.get("customer"),
			"sales_order": r.voucher_no, "kg": kg})
	return out


def _lots(batches=None, lock=False):
	store = _store()
	stock = _in_store(store, batches, lock)
	internal, cache = internal_customers(), {}
	estate = {b: v for b, v in stock.items() if _is_estate(lot_outturn(b, v[0]), internal, cache)}
	holds = _holds(store, list(estate), lock)
	names = {}
	out = []
	for b, (item, kg) in sorted(estate.items()):
		if item not in names:
			names[item] = frappe.get_cached_value("Item", item, "item_name") or item
		held_for = holds.get(b, [])
		held = flt(sum(h["kg"] for h in held_for), PRECISION)
		out.append({"batch": b, "outturn": lot_outturn(b, item), "item_code": item, "grade": names[item],
			"in_store_kg": kg, "held_kg": held, "free_kg": flt(kg - held, PRECISION), "held_for": held_for})
	return out


@frappe.whitelist()
def estate_lots():
	"""Every estate lot with stock in the estate clean store: in store, held (and for whom), free kg."""
	frappe.has_permission("Sales Order", "read", throw=True)
	return _lots()


@frappe.whitelist()
def row_lot(so_detail):
	"""The lot a contract order row holds, from the row's submitted Stock Reservation Entries:
	{"batch", "outturn", "item_code", "held_kg" (still held: qty - delivered), "delivered_kg"}."""
	frappe.has_permission("Sales Order", "read", throw=True)
	sre = frappe.qb.DocType("Stock Reservation Entry")
	sbe = frappe.qb.DocType("Serial and Batch Entry")
	rows = (
		frappe.qb.from_(sbe).join(sre).on(sbe.parent == sre.name)
		.select(sbe.batch_no, sre.item_code, Sum(sbe.qty).as_("qty"), Sum(sbe.delivered_qty).as_("delivered"))
		.where((sbe.parenttype == "Stock Reservation Entry") & (sre.docstatus == 1)
			& (sre.voucher_type == "Sales Order") & (sre.voucher_detail_no == so_detail))
		.groupby(sbe.batch_no, sre.item_code)
		.run(as_dict=True)
	)
	if not rows:
		return {"batch": None, "outturn": None, "item_code": None, "held_kg": 0, "delivered_kg": 0}
	r = rows[0]
	return {"batch": r.batch_no, "outturn": lot_outturn(r.batch_no, r.item_code), "item_code": r.item_code,
		"held_kg": flt(flt(r.qty) - flt(r.delivered), PRECISION), "delivered_kg": flt(r.delivered, PRECISION)}


@frappe.whitelist()
def buyer_contracts(customer):
	"""[{"contract", "currency", "orders": [names]}] of the buyer's (uncancelled) contract orders."""
	frappe.has_permission("Sales Order", "read", throw=True)
	out = {}
	for o in frappe.get_all("Sales Order", filters={"customer": customer, "custom_coffee_sale": 1, "docstatus": ["<", 2]},
			fields=["name", "custom_coffee_contract", "currency"], order_by="creation asc"):
		c = out.setdefault(o.custom_coffee_contract, {"contract": o.custom_coffee_contract, "currency": o.currency, "orders": []})
		c["orders"].append(o.name)
	return list(out.values())


def _season(on_date):
	"""(season year, start, end) on_date falls in: the active Coffee Season (it starts in October, so
	its year is its start year) when it covers on_date, else the calendar year."""
	from upande_coffee.upande_coffee.doctype.coffee_season.coffee_season import get_active_season

	on_date = getdate(on_date)
	season = get_active_season()
	if season and season.get("start_date") and season.get("end_date") \
			and getdate(season["start_date"]) <= on_date <= getdate(season["end_date"]):
		return getdate(season["start_date"]).year, getdate(season["start_date"]), getdate(season["end_date"])
	return on_date.year, getdate(f"{on_date.year}-01-01"), getdate(f"{on_date.year}-12-31")


@frappe.whitelist()
def next_contract_ref(customer, on_date=None):
	"""{first 4 letters of the buyer}-{season year}-{n}: n = 1 + the buyer's distinct contracts dated
	within the season (active Coffee Season, else the calendar year)."""
	frappe.has_permission("Sales Order", "read", throw=True)
	prefix = (re.sub(r"[^A-Za-z]", "", customer or "").upper()[:4]) or "BUYR"
	year, start, end = _season(on_date or nowdate())
	so = frappe.qb.DocType("Sales Order")
	used = set(
		frappe.qb.from_(so).select(so.custom_coffee_contract).distinct()
		.where((so.customer == customer) & (so.custom_coffee_sale == 1) & (so.docstatus < 2)
			& (so.transaction_date >= start) & (so.transaction_date <= end))
		.run(pluck=True)
	)
	taken = set(frappe.get_all("Sales Order", filters={"custom_coffee_contract": ["like", f"{prefix}-{year}-%"]},
		pluck="custom_coffee_contract"))
	n = len(used) + 1
	while f"{prefix}-{year}-{n}" in taken:
		n += 1
	return f"{prefix}-{year}-{n}"


def _party_account_currency(customer, company):
	"""erpnext.accounts.party.get_party_account_currency without its Account permission check
	(Coffee Harvest Manager has no Account access): the currency the buyer is already booked in,
	else of the buyer's receivable account (customer, then customer group, then company default)."""
	from erpnext.accounts.party import get_party_gle_currency

	gle = get_party_gle_currency("Customer", customer, company)
	if gle:
		return gle
	group = frappe.db.get_value("Customer", customer, "customer_group")
	account = (frappe.db.get_value("Party Account", {"parenttype": "Customer", "parent": customer, "company": company}, "account")
		or frappe.db.get_value("Party Account", {"parenttype": "Customer Group", "parent": group, "company": company}, "account")
		or frappe.get_cached_value("Company", company, "default_receivable_account"))
	return frappe.get_cached_value("Account", account, "account_currency") if account else None


def _currency(customer, company):
	from erpnext.setup.utils import get_exchange_rate

	company_currency = frappe.get_cached_value("Company", company, "default_currency")
	currency = (_party_account_currency(customer, company)
		or frappe.db.get_value("Customer", customer, "default_currency") or company_currency)
	rate = 1 if currency == company_currency else flt(get_exchange_rate(currency, company_currency, nowdate()))
	if not rate:
		frappe.throw(_("No exchange rate from {0} to {1} for today: add a Currency Exchange first.").format(currency, company_currency))
	return currency, rate


@frappe.whitelist(methods=["POST"])
def allocate(customer, contract, prices, lots):
	"""One allocation round of a contract: a submitted contract Sales Order for the buyer, one row per lot,
	each row holding exactly its batch with a submitted Stock Reservation Entry. Returns the order name."""
	from upande_coffee.api.journeyapi import _stamp

	prices = frappe.parse_json(prices) or {}
	lots = frappe.parse_json(lots) or []
	contract = (contract or "").strip()
	if not customer or not frappe.db.exists("Customer", customer):
		frappe.throw(_("Choose the buyer."))
	if not contract:
		frappe.throw(_("Give the contract reference."))
	if not lots:
		frappe.throw(_("Choose at least one lot."))
	want = {}
	for l in lots:
		b, kg = (l.get("batch") or "").strip(), flt(l.get("kg"), PRECISION)
		if not b or kg <= 0:
			frappe.throw(_("Each lot needs a batch and kg above 0 ({0}).").format(b or "?"))
		want[b] = flt(want.get(b, 0) + kg, PRECISION)

	store = _store()
	company = frappe.get_cached_value("Warehouse", store, "company")
	# lock the lots: a second allocation of the same lot waits here, then sees the first one's hold
	frappe.db.sql("select name from `tabBatch` where name in %s for update", (tuple(want),))
	try:
		lots_now = {l["batch"]: l for l in _lots(list(want), lock=True)}
	except frappe.QueryDeadlockError:
		# MariaDB >= 11.6 (innodb_snapshot_isolation on) refuses a locking read of rows another user
		# committed after this transaction's snapshot, and rolls the transaction back: someone else
		# just held or moved these lots, so nothing is created and the user retries on fresh figures.
		frappe.throw(_("Lot {0} changed while you were allocating (another allocation or stock move). "
			"Reload the lots and try again.").format(", ".join(want)))
	for b, kg in want.items():
		lot = lots_now.get(b)
		if not lot:
			frappe.throw(_("Lot {0} is not an estate lot with stock in {1}.").format(b, store))
		if kg > lot["free_kg"] + 10 ** -PRECISION:
			frappe.throw(_("Lot {0}: only {1} kg free, {2} kg asked.").format(b, lot["free_kg"], kg))
		if lot["item_code"] not in prices or flt(prices.get(lot["item_code"])) <= 0:
			frappe.throw(_("Give a price per kg for {0}.").format(lot["item_code"]))

	currency, conversion_rate = _currency(customer, company)
	# a contract is one buyer in one currency: its trucks must match every order on ERPNext's customer/currency check
	other = next((o for o in _contract_orders(contract) if o.customer != customer or o.currency != currency), None)
	if other:
		frappe.throw(_("Contract {0} belongs to {1} in {2} (Sales Order {3}): give {4} ({5}) a contract reference of its own.").format(
			contract, other.customer, other.currency, other.name, customer, currency))
	so = frappe.new_doc("Sales Order")
	so.update({"company": company, "customer": customer, "transaction_date": nowdate(), "delivery_date": nowdate(),
		"currency": currency, "conversion_rate": conversion_rate, "custom_coffee_sale": 1,
		"custom_coffee_contract": contract, "reserve_stock": 0, "ignore_pricing_rule": 1})
	for f in ("business_unit", "custom_business_unit"):
		if so.meta.has_field(f):
			so.set(f, BUSINESS_UNIT)
	for b, kg in want.items():
		lot = lots_now[b]
		so.append("items", {"item_code": lot["item_code"], "qty": kg, "uom": "Kilogram", "conversion_factor": 1,
			"rate": flt(prices[lot["item_code"]]), "warehouse": store, "delivery_date": nowdate(),
			"description": f"{lot['grade']} - outturn {lot['outturn']}"})
	_stamp(so)

	frappe.db.savepoint("coffee_allocate")
	try:
		so.insert()
		so.submit()
		for row, b in zip(so.items, want):
			sre = frappe.new_doc("Stock Reservation Entry")
			sre.update({"item_code": row.item_code, "warehouse": store, "has_serial_no": 0, "has_batch_no": 1,
				"voucher_type": "Sales Order", "voucher_no": so.name, "voucher_detail_no": row.name,
				"available_qty": lots_now[b]["free_kg"], "voucher_qty": row.stock_qty, "reserved_qty": want[b],
				"company": company, "stock_uom": row.stock_uom, "reservation_based_on": "Serial and Batch"})
			sre.append("sb_entries", {"batch_no": b, "qty": want[b], "warehouse": store})
			sre.insert()
			sre.submit()
	except Exception:
		try:
			frappe.db.rollback(save_point="coffee_allocate")
		except Exception:
			frappe.db.rollback()  # the server already ended the transaction (deadlock / snapshot error)
		raise
	return so.name


def _contract_orders(contract):
	"""[{name, customer, currency}] of the contract's submitted orders, oldest first."""
	return frappe.get_all("Sales Order", filters={"custom_coffee_contract": contract, "custom_coffee_sale": 1, "docstatus": 1},
		fields=["name", "customer", "currency"], order_by="creation asc")


def _row_batch(so_detail):
	"""The batch a row ever reserved (any Stock Reservation Entry, cancelled included): a fully
	released row has no live reservation left to read it from."""
	return frappe.db.sql("""select sbe.batch_no from `tabSerial and Batch Entry` sbe
		join `tabStock Reservation Entry` sre on sbe.parent = sre.name
		where sbe.parenttype = 'Stock Reservation Entry' and sre.voucher_type = 'Sales Order'
			and sre.voucher_detail_no = %s order by sre.creation desc limit 1""", so_detail)


@frappe.whitelist()
def contract_status(contract):
	"""A contract as the buyer sees it: one entry per lot row over all its orders, and totals by grade.
	held_kg = row qty (what was allocated); dispatched_kg = row delivered qty; released_kg = qty given back
	= qty - delivered - still reserved (derived from the row's live reservation, nothing stored);
	left_kg = held - dispatched - released. grades count dispatched + left (what the buyer still owes for)."""
	frappe.has_permission("Sales Order", "read", throw=True)
	orders = _contract_orders(contract)
	if not orders:
		frappe.throw(_("No contract {0}.").format(contract))
	lots = []
	for o in orders:
		for r in frappe.get_all("Sales Order Item", filters={"parent": o.name, "parenttype": "Sales Order"},
				fields=["name", "item_code", "item_name", "qty", "rate", "delivered_qty"], order_by="idx asc"):
			lot = row_lot(r.name)
			batch = lot["batch"] or (_row_batch(r.name) or [[None]])[0][0]
			qty, delivered = flt(r.qty, PRECISION), flt(r.delivered_qty, PRECISION)
			released = max(flt(qty - delivered - lot["held_kg"], PRECISION), 0)
			lots.append({"sales_order": o.name, "so_detail": r.name, "batch": batch,
				"outturn": lot_outturn(batch, r.item_code) if batch else None, "grade": r.item_name or r.item_code,
				"rate": flt(r.rate), "held_kg": qty, "dispatched_kg": delivered, "released_kg": released,
				"left_kg": flt(qty - delivered - released, PRECISION)})
	grades = {}
	for l in lots:
		g = grades.setdefault((l["grade"], l["rate"]), {"grade": l["grade"], "rate": l["rate"], "kg": 0})
		g["kg"] = flt(g["kg"] + l["held_kg"] - l["released_kg"], PRECISION)
	grades = [dict(g, value=flt(g["kg"] * g["rate"], 2)) for g in grades.values()]
	return {"contract": contract, "customer": orders[0].customer, "currency": orders[0].currency,
		"orders": [o.name for o in orders], "lots": lots, "grades": grades,
		"done": all(l["left_kg"] <= 0.001 for l in lots)}


def _all_delivered_billed(order):
	"""Is everything delivered on the order already invoiced? Per row, billed_amt covers delivered_qty x rate
	(a Closed order refuses invoices from its Delivery Notes and blocks cancelling them, so it may only be
	closed once nothing delivered is left to bill)."""
	return all(flt(r.billed_amt) + 0.005 >= flt(r.delivered_qty) * flt(r.rate)
		for r in frappe.get_all("Sales Order Item", filters={"parent": order, "parenttype": "Sales Order"},
			fields=["billed_amt", "delivered_qty", "rate"]))


@frappe.whitelist(methods=["POST"])
def release_lot(so_detail, kg=None):
	"""Give back kg (default: all that is left) of one contract lot: cancels the row's reservation and, when
	kg remains, reserves the remainder again on the same batch. Closes each order whose rows are all done and whose deliveries are all invoiced.
	Returns contract_status. (Sales Order's "Update Items" is not used: it re-creates reservations without batches.)"""
	frappe.has_permission("Sales Order", "submit", throw=True)
	row = frappe.db.get_value("Sales Order Item", so_detail, ["parent", "item_code", "warehouse", "stock_qty", "stock_uom"], as_dict=True)
	so = frappe.db.get_value("Sales Order", row.parent, ["docstatus", "custom_coffee_sale", "custom_coffee_contract", "company"], as_dict=True) if row else None
	if not so or so.docstatus != 1 or not so.custom_coffee_sale:
		frappe.throw(_("{0} is not a row of a contract order.").format(so_detail))
	lot = row_lot(so_detail)
	if not lot["batch"]:
		frappe.throw(_("Nothing is held on this row."))
	frappe.db.sql("select name from `tabBatch` where name = %s for update", lot["batch"])
	lot = row_lot(so_detail)
	left = lot["held_kg"]
	kg = left if kg in (None, "") else flt(kg, PRECISION)
	if kg <= 0 or kg > left + 10 ** -PRECISION:
		frappe.throw(_("Lot {0}: release between 0 and {1} kg ({2} kg asked).").format(lot["batch"], left, kg))
	remain = flt(left - kg, PRECISION)

	frappe.db.savepoint("coffee_release")
	try:
		for name in frappe.get_all("Stock Reservation Entry", filters={"voucher_type": "Sales Order",
				"voucher_detail_no": so_detail, "docstatus": 1}, pluck="name"):
			frappe.get_doc("Stock Reservation Entry", name).cancel()
		if remain > 0:
			free = next((l["free_kg"] for l in _lots([lot["batch"]]) if l["batch"] == lot["batch"]), remain)
			sre = frappe.new_doc("Stock Reservation Entry")
			sre.update({"item_code": row.item_code, "warehouse": row.warehouse, "has_serial_no": 0, "has_batch_no": 1,
				"voucher_type": "Sales Order", "voucher_no": row.parent, "voucher_detail_no": so_detail,
				"available_qty": free, "voucher_qty": row.stock_qty, "reserved_qty": remain,
				"company": so.company, "stock_uom": row.stock_uom, "reservation_based_on": "Serial and Batch"})
			sre.append("sb_entries", {"batch_no": lot["batch"], "qty": remain, "warehouse": row.warehouse})
			sre.insert()
			sre.submit()
	except Exception:
		try:
			frappe.db.rollback(save_point="coffee_release")
		except Exception:
			frappe.db.rollback()
		raise

	_close_done(contract_status(so.custom_coffee_contract))
	return contract_status(so.custom_coffee_contract)


def _close_done(status):
	"""Close each order of the contract (status = contract_status) whose rows are all done (nothing left) and whose
	deliveries are all invoiced. Returns the names it closed."""
	from erpnext.selling.doctype.sales_order.sales_order import update_status

	closed = []
	for order in status["orders"]:
		mine = [l for l in status["lots"] if l["sales_order"] == order]
		if mine and all(l["left_kg"] <= 0.001 for l in mine) and _all_delivered_billed(order) \
				and frappe.db.get_value("Sales Order", order, "status") != "Closed":
			update_status("Closed", order)
			closed.append(order)
	return closed


@frappe.whitelist(methods=["POST"])
def close_done_orders(contract):
	"""Close the contract's finished orders: every row dispatched or released and every truck invoiced (a fully
	released order otherwise stays "To Deliver" after its trucks are invoiced). Returns the names closed."""
	frappe.has_permission("Sales Order", "submit", throw=True)
	return _close_done(contract_status(contract))


def held_lots_message(batches, holds=None):
	"""None, or "Held for {customer} on contract {contract} ({order}): {batch} {kg} kg, ..." naming every hold on
	these batches in the estate store (holds: already read {batch: [hold]}, e.g. only other orders' holds). Called
	before the app's own stock moves out of the store (outturn cancel, stock reset) and by the held-lot guards;
	the caller throws it. No batches: no query."""
	if not batches:
		return None
	if holds is None:
		holds = _holds(_store(), list(batches))
	parts = [f"Held for {h['customer']} on contract {h['contract']} ({h['sales_order']}): {b} {h['kg']} kg"
		for b in batches for h in holds.get(b, [])]
	return ", ".join(parts) or None


def _bag_kg():
	return flt(frappe.get_cached_doc("Coffee Settings").bag_weight_kg) or 60


@frappe.whitelist(methods=["POST"])
def load_truck(contract, lines, permit, vehicle, driver, destination):
	"""One truck against a contract: a draft Delivery Note taking each chosen lot's kg (bags x bag kg + pockets)
	from its reserved batch. lines: [{"so_detail", "bags", "pockets"}], rows of any of the contract's orders.
	Each row keeps its order link, its batch and its outturn (custom_outturn_number), so the outturn over-dispatch
	guard, the weighbridge and the dispatch report see it. Returns the Delivery Note name."""
	from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note

	from upande_coffee.api.journeyapi import _stamp

	frappe.has_permission("Delivery Note", "create", throw=True)
	lines = frappe.parse_json(lines) or []
	contract = (contract or "").strip()
	if not lines:
		frappe.throw(_("Choose at least one lot to load."))
	bag_kg = _bag_kg()

	# check every line before building anything
	rows, lots, want, orders = {}, {}, {}, []
	for l in lines:
		sd = (l.get("so_detail") or "").strip()
		row = frappe.db.get_value("Sales Order Item", sd, ["parent", "item_code"], as_dict=True) if sd else None
		so = frappe.db.get_value("Sales Order", row.parent, ["docstatus", "custom_coffee_sale", "custom_coffee_contract"],
			as_dict=True) if row else None
		if not so or so.docstatus != 1 or not so.custom_coffee_sale or so.custom_coffee_contract != contract:
			frappe.throw(_("{0} is not a lot of contract {1}.").format(sd or "?", contract))
		if sd in want:
			frappe.throw(_("Row {0} is on the truck twice.").format(sd))
		rows[sd] = row
		if row.parent not in orders:
			orders.append(row.parent)
		want[sd] = None
	frappe.db.sql("select name from `tabBatch` where name in %s for update",
		(tuple({(_row_batch(sd) or [[sd]])[0][0] for sd in want}),))
	for l in lines:
		sd = l["so_detail"].strip()
		lot = row_lot(sd)
		name = lot["batch"] or (_row_batch(sd) or [[sd]])[0][0]
		bags, pockets = flt(l.get("bags")), flt(l.get("pockets"), PRECISION)
		if bags < 0 or bags != int(bags):
			frappe.throw(_("Lot {0}: bags must be a whole number ({1}).").format(name, l.get("bags")))
		if pockets < 0 or pockets >= bag_kg:
			frappe.throw(_("Lot {0}: pockets must be under a full bag ({1} kg), {2} kg given.").format(name, bag_kg, pockets))
		kg = flt(bags * bag_kg + pockets, PRECISION)
		if kg <= 0:
			frappe.throw(_("Lot {0}: load more than 0 kg.").format(name))
		if not lot["batch"] or kg > lot["held_kg"] + 10 ** -PRECISION:
			frappe.throw(_("Lot {0}: only {1} kg left on contract {2}, {3} kg loaded.").format(name, lot["held_kg"], contract, kg))
		lots[sd], want[sd] = lot, (int(bags), pockets, kg)

	drafts = frappe.db.get_all("Delivery Note Item", filters={"so_detail": ["in", list(want)], "docstatus": 0},
		fields=["parent", "so_detail"])
	if drafts:
		frappe.throw(_("Lot {0} is already on draft truck {1}: submit or delete that note first.").format(
			", ".join(sorted({lots[d.so_detail]["batch"] for d in drafts})), ", ".join(sorted({d.parent for d in drafts}))))

	dn = None
	for order in orders:
		dn = make_delivery_note(order, target_doc=dn, kwargs={"for_reserved_stock": 1})
	keep = []
	for i in dn.items:
		if i.so_detail in want and i.so_detail not in {k.so_detail for k in keep}:
			keep.append(i)
	missing = [lots[sd]["batch"] for sd in want if sd not in {k.so_detail for k in keep}]
	if missing:
		frappe.throw(_("Lot {0}: nothing reserved left to load.").format(", ".join(missing)))
	# with Stock Settings' batch fields off ERPNext saves a bundle of the whole reservation on each mapped row:
	# drop those (this truck takes less), the row's batch field makes the bundle at save
	bundles = {i.serial_and_batch_bundle for i in dn.items if i.get("serial_and_batch_bundle")}
	dn.set("items", keep)
	store = _store()
	for idx, i in enumerate(dn.items, 1):
		lot = lots[i.so_detail]
		bags, pockets, kg = want[i.so_detail]
		i.idx = idx
		i.qty = kg
		i.stock_qty = flt(kg * flt(i.conversion_factor or 1), PRECISION)
		i.custom_no_of_bags = bags
		i.custom_no_of_pockets = pockets
		i.custom_outturn_number = lot_outturn(lot["batch"], i.item_code)
		i.batch_no = lot["batch"]
		i.use_serial_batch_fields = 1
		i.serial_and_batch_bundle = None
		i.warehouse = store
	dn.update({"custom_dispatch_permit": (permit or "").strip(), "vehicle_no": (vehicle or "").strip(),
		"driver_name": (driver or "").strip(), "custom_dispatch_destination": (destination or "").strip()})
	_stamp(dn, sales_order=orders[0])
	dn.insert()
	for b in bundles:
		if frappe.db.get_value("Serial and Batch Bundle", b, "docstatus") == 0:
			frappe.delete_doc("Serial and Batch Bundle", b, ignore_permissions=True)
	return dn.name


def validate_contract_truck(doc, method=None):
	"""Delivery Note validate: a row of a contract order must come from load_truck (it carries its outturn), take
	only the batch its order row holds, and no more than is still held on that row (this note not yet counted:
	drafts and submit both read the reservation before it delivers). Notes with no outturn rows and no Endebess
	order rows (roses, charges) leave at once, without a DB read."""
	from upande_coffee.selling_hooks import is_coffee_document

	if not any(row.get("custom_outturn_number") for row in doc.items) and not (
			is_coffee_document(doc) and any(row.get("against_sales_order") for row in doc.items)):
		return
	if doc.get("is_return"):
		return  # a return brings coffee back; it takes nothing held
	orders = {row.against_sales_order for row in doc.items if row.get("against_sales_order")}
	if not orders:
		return
	contract = {o.name: o.custom_coffee_contract for o in frappe.get_all("Sales Order",
		filters={"name": ["in", list(orders)], "custom_coffee_sale": 1}, fields=["name", "custom_coffee_contract"])}
	if not contract:
		return
	for row in doc.items:
		if row.get("against_sales_order") in contract and (not row.get("custom_outturn_number") or not row.get("so_detail")):
			frappe.throw(_("Contract {0}: load trucks with Load truck so each line keeps its lot (row {1}).").format(
				contract[row.against_sales_order], row.idx))
	details = sorted({row.so_detail for row in doc.items if row.get("against_sales_order") in contract})
	# lock the lots, as allocate and release_lot do: two trucks of one lot submit one after the other
	lot_batches = {b for sd in details for b in [(_row_batch(sd) or [[None]])[0][0]] if b}
	if lot_batches:
		frappe.db.sql("select name from `tabBatch` where name in %s for update", (tuple(lot_batches),))
	taken = {}
	for row in doc.items:
		if row.get("against_sales_order") not in contract or not row.get("so_detail"):
			continue
		lot = taken.setdefault(row.so_detail, dict(row_lot(row.so_detail), kg=0))
		if not lot["batch"]:
			frappe.throw(_("Row {0}: nothing is held on this contract lot any more.").format(row.idx))
		if row.get("batch_no") != lot["batch"]:
			frappe.throw(_("Row {0}: contract lot {1} must leave from its own batch, not {2}.").format(
				row.idx, lot["batch"], row.get("batch_no") or _("no batch")))
		lot["kg"] = flt(lot["kg"] + flt(row.qty) * flt(row.conversion_factor or 1), PRECISION)
		if lot["kg"] > lot["held_kg"] + 10 ** -PRECISION:
			frappe.throw(_("Lot {0}: only {1} kg left on the contract, this note takes {2} kg.").format(
				lot["batch"], lot["held_kg"], lot["kg"]))


# ── held lots vs every other stock document ────────────────────────────────
# ERPNext v16 protects a batch reservation only for documents linked to the reserving order's kind (validate_reserved_batches:
# Sales Order / Work Order rows) and per item + warehouse (Bin reserved stock): a desk Material Issue, a Delivery Note
# without an order or a Sales Invoice with stock can still take a held lot's kg while other batches of the grade cover
# the Bin. These guards refuse any stock document that leaves a held batch with less than the holds of other orders.


def row_batches(row, *bundle_fields):
	"""The batches a stock row moves: its batch field, else the batches of its bundle(s)."""
	if row.get("batch_no"):
		return {row.batch_no}
	bundles = [row.get(f) for f in (bundle_fields or ("serial_and_batch_bundle",)) if row.get(f)]
	if not bundles:
		return set()
	return set(frappe.get_all("Serial and Batch Entry", filters={"parent": ["in", bundles], "batch_no": ("is", "set")},
		pluck="batch_no"))


def refuse_if_holds_eaten(doc, rows, left=None):
	"""rows: [(row, warehouse, own order or None)] taking stock out of warehouse. For each batch a row moves, the stock
	left in that warehouse must cover what OTHER orders still hold on the batch (the row's own order may take its own
	hold). left: {batch: kg} when the caller knows what will be left (before the ledger posts); else the ledger is read
	(after this document posted). Throws naming the holds (buyer, contract, order); returns quietly otherwise."""
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	by_wh = {}
	for row, wh, own in rows:
		for b in row_batches(row):
			by_wh.setdefault(wh, []).append((row, b, own))
	for wh, items in by_wh.items():
		holds = _holds(wh, sorted({b for _r, b, _o in items}))
		for row, b, own in items:
			others = [h for h in holds.get(b, []) if h["sales_order"] != own]
			held = flt(sum(h["kg"] for h in others), PRECISION)
			if held <= 0:
				continue
			now = flt(left[b] if left and b in left else get_batch_qty(b, wh, consider_negative_batches=True), PRECISION)
			if now + 10 ** -PRECISION >= held:
				continue
			frappe.throw(
				_("The batch {0} is held for buyers: {1} kg still held by other orders, but {2} {3} leaves only {4} kg "
					"of it in {5} (row {6}{7}). {8}. Release the lot on its contract first, or take free coffee.").format(
					frappe.bold(b), held, _(doc.doctype), frappe.bold(doc.name or _("(new)")), now, wh, row.idx,
					_(", against Sales Order {0}").format(frappe.bold(own)) if own else "",
					held_lots_message([b], {b: others})),
				title=_("Reserved Batch Conflict"),
			)


def _out_rows(doc):
	"""In memory: (row, source warehouse) of the rows taking stock OUT of a warehouse with a batch or bundle."""
	out = []
	for row in doc.get("items") or []:
		if doc.doctype == "Stock Entry":
			wh = row.get("s_warehouse")
		else:
			wh = row.get("warehouse")
		if wh and (row.get("batch_no") or row.get("serial_and_batch_bundle")):
			out.append((row, wh))
	return out


def guard_held_lots(doc, method=None):
	"""on_submit of Stock Entry, Delivery Note, Sales Invoice (stock posted): a row taking a batch out of the estate
	clean store must leave the batch at least what other orders hold. Rows elsewhere, cancels and returns (they put
	stock back) and invoices without stock leave at once, in memory: no DB read for roses documents (the store is read
	from the cached Coffee Settings only when some row moves a batch out of a warehouse). Truck rows (a Delivery Note
	with lot rows) are left to the note's fair reserved-batch check (overrides/delivery_note.py), which ran on the same
	helper when the ledger posted."""
	if doc.docstatus != 1 or doc.get("is_return"):
		return
	if doc.doctype == "Sales Invoice" and not doc.get("update_stock"):
		return
	rows = _out_rows(doc)
	if not rows:
		return
	store = _store()
	rows = [r for r, wh in rows if wh == store]
	if not rows:
		return
	trucks = doc.doctype == "Delivery Note" and any(r.get("custom_outturn_number") for r in doc.items)
	own_field = {"Delivery Note": "against_sales_order", "Sales Invoice": "sales_order"}.get(doc.doctype)
	refuse_if_holds_eaten(doc, [(r, store, r.get(own_field) if own_field else None) for r in rows
		if not (trucks and r.get("against_sales_order"))])


def guard_held_lots_count(doc, method=None):
	"""before_validate of Stock Reconciliation, on submit only: a count of a batch in the estate clean store below what
	orders hold on it is refused, naming the holds. (ERPNext's own validate then refuses any recount of an item and
	warehouse with reservations, without naming them; this runs first so the user sees whose coffee it is.) The
	count is what the batch is left with. In memory first: no DB read unless a row counts a batch in a warehouse."""
	if getattr(doc, "_action", None) != "submit":
		return
	# a row counted at or above the qty it last read (current_qty) takes nothing out
	rows = [(r, wh) for r, wh in _out_rows(doc) if not (r.get("current_qty") and flt(r.qty) >= flt(r.current_qty))]
	if not rows:
		return
	store = _store()
	rows = [r for r, wh in rows if wh == store]
	if not rows:
		return
	left = {}
	for r in rows:
		if r.get("batch_no"):
			left[r.batch_no] = flt(left.get(r.batch_no, 0) + flt(r.qty), PRECISION)
		else:
			for e in frappe.get_all("Serial and Batch Entry", filters={"parent": r.serial_and_batch_bundle,
					"batch_no": ("is", "set")}, fields=["batch_no", "qty"]):
				left[e.batch_no] = flt(left.get(e.batch_no, 0) + abs(flt(e.qty)), PRECISION)
	refuse_if_holds_eaten(doc, [(r, store, None) for r in rows], left=left)
