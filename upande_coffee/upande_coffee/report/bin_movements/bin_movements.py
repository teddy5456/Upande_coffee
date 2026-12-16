# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Bin Movements -- the supervisor's store -> dry mill check.

Daily balance: each storage bin's opening and closing kg (parchment items
only) with what came in off the tables or from another bin and what left for
the dry mill or for another bin, every movement tied to a weighbridge ticket.
Anything else that touched the bin (a receipt, a manual transfer) is shown as
"other" so the columns add up. Dry mill trips: every Bins -> dry mill ticket
and the Coffee Intake it produced. Unweighed moves: stock that left a bin
with no weighbridge ticket behind it."""

import json

import frappe
from frappe import _
from frappe.utils import add_days, flt, get_datetime, getdate, now_datetime, today

from upande_coffee import parchment
from upande_coffee.post_harvest.bins import bin_rows

# Load types are found by their next step (Sensor Settings → Weights & Scales), so a
# renamed load type still reports: tables → bins, bins → dry mill.
TABLES = "Coffee Drying Removal"
DRY_MILL = "Coffee Internal Intake"
VIEWS = ("Daily balance", "Dry mill trips", "Unweighed moves")
KG_TOLERANCE = 1  # kg between the ticket and the posted intake before it is flagged


def execute(filters=None):
	filters = frappe._dict(filters or {})
	to_date = getdate(filters.get("to_date") or today())
	from_date = getdate(filters.get("from_date") or add_days(to_date, -((to_date.weekday()))))
	view = filters.get("view") if filters.get("view") in VIEWS else VIEWS[0]
	bins = _bins(filters.get("warehouse"))
	build = {"Daily balance": _daily, "Dry mill trips": _trips, "Unweighed moves": _unweighed}[view]
	columns, data = build(bins, from_date, to_date, filters.get("warehouse"))
	return columns, data


def _bins(only=None):
	names = [r.warehouse for r in bin_rows(active_only=False)] or parchment.bin_warehouses()
	names = list(dict.fromkeys(names))
	return [only] if only else names


def _col(fieldname, label, fieldtype="Data", width=110, options=None):
	c = {"fieldname": fieldname, "label": _(label), "fieldtype": fieldtype, "width": width}
	if options:
		c["options"] = options
	return c


def _ticket_links(ticket):
	links = ticket.get("links")
	if isinstance(links, str):
		try:
			links = json.loads(links) if links.strip() else {}
		except ValueError:
			links = {}
	return links if isinstance(links, dict) else {}


def _sles(bins, from_date, to_date, outflow_only=False):
	items = list(parchment.type_items())
	if not bins or not items:
		return []
	sle = frappe.qb.DocType("Stock Ledger Entry")
	q = (frappe.qb.from_(sle)
		.select(sle.posting_date, sle.warehouse, sle.voucher_type, sle.voucher_no, sle.item_code, sle.actual_qty)
		.where((sle.is_cancelled == 0) & sle.warehouse.isin(bins) & sle.item_code.isin(items)
			& (sle.posting_date >= from_date) & (sle.posting_date <= to_date))
		.orderby(sle.posting_date).orderby(sle.posting_time).orderby(sle.creation))
	if outflow_only:
		q = q.where(sle.actual_qty < 0)
	return q.run(as_dict=True)


def _opening(bins, from_date):
	items = list(parchment.type_items())
	if not bins or not items:
		return {}
	rows = frappe.db.sql("""SELECT warehouse, SUM(actual_qty) AS qty FROM `tabStock Ledger Entry`
		WHERE is_cancelled = 0 AND warehouse IN %(w)s AND item_code IN %(i)s AND posting_date < %(d)s
		GROUP BY warehouse""", {"w": bins, "i": items, "d": from_date}, as_dict=True)
	return {r.warehouse: flt(r.qty, 3) for r in rows}


def _voucher_sets(vouchers):
	"""Of the given SLE vouchers: the ticket-backed kg per (repack entry, bin) off the
	tables, and the Stock Entries of bin-to-bin allocations and ticketed intakes."""
	vouchers = list(vouchers)
	if not vouchers:
		return {}, set(), set()
	tables = {}
	for r in frappe.db.sql("""SELECT da.linked_repack_entry AS se, IFNULL(r.target_bin, '') AS bin, SUM(r.final_weight_kg) AS kg
		FROM `tabDrying Assignment` da JOIN `tabDrying Type Removal` r ON r.parent = da.name
		WHERE da.docstatus = 1 AND da.linked_repack_entry IN %s AND IFNULL(r.weighbridge_ticket, '') != ''
		GROUP BY da.linked_repack_entry, r.target_bin""", [vouchers], as_dict=True):
		tables[(r.se, r.bin)] = flt(r.kg, 3)
	# A ticketed trip posts its own entry the moment the truck tips: one entry, one row.
	for r in frappe.db.sql("""SELECT r.stock_entry AS se, IFNULL(r.target_bin, '') AS bin, SUM(r.final_weight_kg) AS kg
		FROM `tabDrying Assignment` da JOIN `tabDrying Early Removal` r ON r.parent = da.name
		WHERE da.docstatus < 2 AND IFNULL(r.weighbridge_ticket, '') != '' AND r.stock_entry IN %s
		GROUP BY r.stock_entry, r.target_bin""", [vouchers], as_dict=True):
		tables[(r.se, r.bin)] = flt(r.kg, 3)
	pair = {r[0] for r in frappe.db.sql("""SELECT stock_entry FROM `tabCoffee Weighbridge Allocation`
		WHERE docstatus = 1 AND stock_entry IN %s""", [vouchers])}
	intake = {r[0] for r in frappe.db.sql("""SELECT intake_stock_entry FROM `tabCoffee Intake`
		WHERE docstatus = 1 AND IFNULL(weighbridge_ticket, '') != '' AND intake_stock_entry IN %s""", [vouchers])}
	return tables, pair, intake


def _load_types(handler):
	from upande_sensors.api import weighing_config as wc

	return [lt.name for lt in wc.load_types(active_only=False) if lt.allocation_handler == handler]


def _tickets(handler, from_date, to_date, extra=""):
	names = _load_types(handler)
	if not names:
		return []
	return frappe.db.sql(f"""SELECT name, created_at, posting_date, net_kg, links, allocation_status
		FROM `tabWeighbridge Ticket`
		WHERE status = 'Valid' AND load_type IN %(lt)s AND posting_date BETWEEN %(f)s AND %(t)s {extra}
		ORDER BY created_at""", {"lt": names, "f": from_date, "t": to_date}, as_dict=True)


def _daily(bins, from_date, to_date, only=None):
	columns = [
		_col("date", "Date", "Date", 95), _col("bin", "Bin", "Link", 140, "Warehouse"),
		_col("opening_kg", "Opening kg", "Float"), _col("in_tables_kg", "In from tables kg", "Float"),
		_col("in_bin_kg", "In from bin kg", "Float"), _col("out_dry_mill_kg", "Out to dry mill kg", "Float"),
		_col("out_bin_kg", "Out to bin kg", "Float"), _col("other_kg", "Other (net) kg", "Float"),
		_col("closing_kg", "Closing kg", "Float"), _col("awaiting_office", "Tickets awaiting office", "Int", 120),
	]
	sles = _sles(bins, from_date, to_date)
	tables, pair, intake = _voucher_sets({s.voucher_no for s in sles})
	# A repack entry carries debes for several tickets or none: only the kg that removal
	# rows with a ticket account for (per bin) counts as "in from tables"; the rest of
	# its inflow is "other". A removal row with no target bin backs any bin of the entry.
	budget = dict(tables)
	days = {}  # (date, bin) -> figures
	blank = lambda: dict.fromkeys(("in_tables_kg", "in_bin_kg", "out_dry_mill_kg", "out_bin_kg", "other_kg"), 0.0)  # noqa: E731
	for s in sles:
		d = days.setdefault((s.posting_date, s.warehouse), blank())
		qty, no = flt(s.actual_qty), s.voucher_no
		key = (no, s.warehouse) if (no, s.warehouse) in budget else (no, "")
		if qty > 0 and budget.get(key, 0) > 0:
			take = min(qty, budget[key])
			budget[key] -= take
			d["in_tables_kg"] += take
			d["other_kg"] += qty - take
		elif no in pair:
			d["in_bin_kg" if qty > 0 else "out_bin_kg"] += abs(qty)
		elif no in intake and qty < 0:
			d["out_dry_mill_kg"] += abs(qty)
		else:
			d["other_kg"] += qty
	awaiting = {}
	for t in _tickets(TABLES, from_date, to_date, "AND allocation_status = 'To Allocate'"):
		loc = _ticket_links(t).get("location")
		if loc and loc in bins:
			awaiting[(t.posting_date, loc)] = awaiting.get((t.posting_date, loc), 0) + 1
			days.setdefault((t.posting_date, loc), blank())
	opening = _opening(bins, from_date)
	# a bin holding coffee but quiet in the range still shows its balance on the first day
	quiet = {wh for _d, wh in days}
	for wh, qty in opening.items():
		if abs(qty) > 0.001 and wh not in quiet:
			days[(getdate(from_date), wh)] = blank()
	data = []
	running = dict(opening)
	for (date, wh), d in sorted(days.items(), key=lambda kv: (kv[0][1], kv[0][0])):
		start = flt(running.get(wh, 0), 3)
		net = d["in_tables_kg"] + d["in_bin_kg"] - d["out_dry_mill_kg"] - d["out_bin_kg"] + d["other_kg"]
		running[wh] = start + net
		data.append({"date": date, "bin": wh, "opening_kg": start, **{k: flt(v, 3) for k, v in d.items()},
			"closing_kg": flt(start + net, 3), "awaiting_office": awaiting.get((date, wh), 0)})
	data.sort(key=lambda r: (r["date"], r["bin"]))
	return columns, data


def _trips(bins, from_date, to_date, only=None):
	columns = [
		_col("ticket", "Ticket", "Link", 150, "Weighbridge Ticket"), _col("created_at", "Weighed", "Datetime", 150),
		_col("bin", "Bin", "Link", 130, "Warehouse"), _col("net_kg", "Net kg", "Float"),
		_col("coffee_intake", "Coffee Intake", "Link", 150, "Coffee Intake"), _col("intake_status", "Intake", "Data", 80),
		_col("posted_kg", "Weighed kg on intake", "Float", 130), _col("book_kg", "Book kg", "Float"),
		_col("gain_loss_kg", "Gain / loss kg", "Float"), _col("flag", "Flag", "Data", 140),
	]
	tickets = _tickets(DRY_MILL, from_date, to_date)
	intakes = {}
	if tickets:
		# The intake books the net of the bags (gross - bags x tare), capped at what the
		# books hold; the weighbridge weighed the gross. Compare like with like.
		for i in frappe.db.sql("""SELECT i.name, i.docstatus, i.weighbridge_ticket,
				(SELECT SUM(IF(IFNULL(gross_kg, 0) > 0, gross_kg, qty_kg)) FROM `tabCoffee Intake Item`
					WHERE parent = i.name) AS kg,
				(SELECT SUM(qty_kg) FROM `tabCoffee Intake Item` WHERE parent = i.name) AS book_kg,
				(SELECT SUM(gain_loss_kg) FROM `tabCoffee Intake Item` WHERE parent = i.name) AS gain_loss_kg
			FROM `tabCoffee Intake` i WHERE i.docstatus < 2 AND i.weighbridge_ticket IN %s ORDER BY i.docstatus""",
				[[t.name for t in tickets]], as_dict=True):
			intakes.setdefault(i.weighbridge_ticket, i)
			if i.docstatus == 1:  # a posted intake wins over a draft one
				intakes[i.weighbridge_ticket] = i
	cutoff = add_days(now_datetime(), -1)
	data = []
	for t in tickets:
		loc = _ticket_links(t).get("location") or ""
		if only and loc != only:
			continue
		i = intakes.get(t.name)
		status = "none" if not i else ("posted" if i.docstatus == 1 else "draft")
		posted = flt(i.kg, 3) if i and i.docstatus == 1 else 0
		book = flt(i.book_kg, 3) if i and i.docstatus == 1 else 0
		gain_loss = flt(i.gain_loss_kg, 3) if i and i.docstatus == 1 else 0
		flag = ""
		if not i:
			flag = "no intake"
		elif i.docstatus == 0 and t.created_at and get_datetime(t.created_at) < cutoff:
			flag = "draft over 1 day"
		elif i.docstatus == 1 and abs(posted - flt(t.net_kg)) > KG_TOLERANCE:
			flag = "kg differs"
		data.append({"ticket": t.name, "created_at": t.created_at, "bin": loc, "net_kg": flt(t.net_kg, 3),
			"coffee_intake": i.name if i else "", "intake_status": status, "posted_kg": posted, "book_kg": book,
			"gain_loss_kg": gain_loss, "flag": flag})
	return columns, data


def _unweighed(bins, from_date, to_date, only=None):
	columns = [
		_col("date", "Date", "Date", 95), _col("bin", "Bin", "Link", 140, "Warehouse"),
		_col("voucher_type", "Voucher type", "Data", 120),
		_col("voucher_no", "Voucher", "Dynamic Link", 160, "voucher_type"),
		_col("item_code", "Item", "Link", 160, "Item"), _col("kg", "Kg out", "Float"),
	]
	sles = _sles(bins, from_date, to_date, outflow_only=True)
	_tables, pair, intake = _voucher_sets({s.voucher_no for s in sles})
	data = [{"date": s.posting_date, "bin": s.warehouse, "voucher_type": s.voucher_type, "voucher_no": s.voucher_no,
			"item_code": s.item_code, "kg": flt(abs(s.actual_qty), 3)}
		for s in sles
		if s.voucher_no not in pair and s.voucher_no not in intake]
	return columns, data
