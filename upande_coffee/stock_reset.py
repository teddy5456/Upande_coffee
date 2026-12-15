# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Reset coffee stock to a physical count: the factory's monthly stocks sheet.

    bench --site <site> execute upande_coffee.stock_reset.run \\
        --kwargs "{'path': '/path/stocks.xlsx', 'sheet': 'DEC', 'posting_date': '2026-12-01'}"

Dry run by default: prints every (item, warehouse[, batch]) line with the
system's figure, the count and the change. Pass 'apply': 1 to post ONE Stock
Reconciliation that sets every coffee item in every warehouse to the count —
anything the count does not mention (the old generic COFFEE-PARCHMENT,
leftover cherry batches, stale dry-mill stock) goes to zero.

The sheet ("Coffee Summary", one tab per month) is read as:
    rows P1, P2, P3, PL, MB, NATURALS
    E      debes on the drying tables now      -> Drying Tables warehouse
                                                  (debes x Parchment Type kg per debe)
    G..L   BIN 1..BIN 6 kg                    -> each bin, by parchment type
    O      "Issue to Mill" kg (P1 row)         -> taken OUT of the bins: the sheet
                                                  keeps bin columns as running intake
                                                  and never subtracts the issue
    P/Q    "Mill stocks" grade + kg            -> clean store, by grade
    C      wet mill debes (always empty)       -> cherry in the wet mill = 0

Outgrowers' parchment at the dry mill is not on the estate sheet: by default
it is kept as the documents say (received on Coffee Intakes less what their
Outturn Statements milled)."""

import json

import frappe
from frappe import _
from frappe.utils import flt, getdate, nowdate

from upande_coffee import parchment

SHEET_ROWS = {"P1": "P1", "P2": "P2", "P3": "P3", "PL": "PL", "MB": "Mbuni", "NATURALS": "Naturals"}
BIN_COLUMNS = "GHIJKL"  # BIN 1 .. BIN 6
GRADE_ALIASES = {"OTHERS": "UG", "BELOW": "UG", "C ": "C"}


# ── reading the sheet ──────────────────────────────────────────────────────


def read_sheet(path, sheet="DEC"):
	"""Counts on one tab of the stocks sheet, as plain numbers."""
	import openpyxl

	ws = openpyxl.load_workbook(path, data_only=True)[sheet]
	types, grades, issue = {}, {}, 0
	for r in range(1, 40):
		label = str(ws[f"A{r}"].value or "").strip().upper()
		if label in SHEET_ROWS:
			ptype = SHEET_ROWS[label]
			types[ptype] = {
				"tables_debes": flt(ws[f"E{r}"].value),
				"bins": {i + 1: flt(ws[f"{c}{r}"].value) for i, c in enumerate(BIN_COLUMNS)},
				"wet_mill_debes": flt(ws[f"C{r}"].value),
			}
			issue += flt(ws[f"O{r}"].value)
			grade = str(ws[f"P{r}"].value or "").strip()
			if grade and flt(ws[f"Q{r}"].value):
				grades[grade] = flt(ws[f"Q{r}"].value)
	if not types:
		frappe.throw(_("No P1/P2/.../NATURALS rows found on sheet {0}.").format(sheet))
	return {"types": types, "grades": grades, "issue_to_mill": issue}


def _bin_name(n, company):
	prefix = (frappe.get_cached_doc("Coffee Settings").get("bin_warehouse_prefix") or "BIN").strip()
	abbr = frappe.get_cached_value("Company", company, "abbr")
	return f"{prefix} {n} - {abbr}"


def _grade_item(grade):
	code = GRADE_ALIASES.get(grade.upper(), grade).strip()
	for candidate in (f"Coffee Grade {code}", code):
		if frappe.db.exists("Item", candidate):
			return candidate
	frappe.throw(_("No item for clean grade {0} (looked for 'Coffee Grade {1}').").format(grade, code))


def sheet_targets(counts, company, issue_from=None):
	"""{(item, warehouse): kg} the sheet says is there."""
	s = frappe.get_cached_doc("Coffee Settings")
	tables = s.get("drying_tables_warehouse")
	if not tables:
		frappe.throw(_("Set the Drying Tables Warehouse in Coffee Settings first."))
	out = {}

	def add(item, wh, kg):
		if flt(kg) > 0:
			out[(item, wh)] = flt(out.get((item, wh), 0) + flt(kg), 3)

	bins = {}  # (ptype, bin no) -> kg
	for ptype, c in counts["types"].items():
		item = parchment.item_for_type(ptype)
		add(item, tables, c["tables_debes"] * parchment.kg_per_debe(ptype))
		for n, kg in c["bins"].items():
			if kg:
				bins[(ptype, n)] = kg

	# Issue to mill came out of the P1 bins: by default the bin whose count is
	# closest to the issue (it was emptied to the mill), then the fullest.
	left = flt(counts["issue_to_mill"])
	p1_bins = [n for (t, n) in bins if t == "P1"]
	closest = min(p1_bins, key=lambda n: abs(bins[("P1", n)] - left)) if p1_bins else None
	order = issue_from or ([closest] if closest else []) + sorted(
		[n for n in p1_bins if n != closest], key=lambda n: -bins[("P1", n)]
	)
	issued = []
	for n in order:
		if left <= 0:
			break
		take = min(bins.get(("P1", n), 0), left)
		if take > 0:
			bins[("P1", n)] -= take
			left -= take
			issued.append((n, take))
	if left > 0.01:
		frappe.throw(_("Issue to mill ({0} kg) is more than the P1 bins hold.").format(counts["issue_to_mill"]))

	for (ptype, n), kg in bins.items():
		add(parchment.item_for_type(ptype), _bin_name(n, company), kg)
	for grade, kg in counts["grades"].items():
		add(_grade_item(grade), s.milled_store_warehouse, kg)
	return out, issued


# ── what the system holds ──────────────────────────────────────────────────


def coffee_items():
	s = frappe.get_cached_doc("Coffee Settings")
	groups = frappe.get_all(
		"Item Group", filters={"name": ["like", "Coffee%"]}, pluck="name"
	)
	items = set(frappe.get_all("Item", filters={"item_group": ["in", groups], "is_stock_item": 1}, pluck="name"))
	items.update(i for i in (s.cherry_item, s.parchment_item) if i)
	items.update(parchment.type_items())
	return sorted(items)


def current_balances(items, company):
	"""{(item, warehouse, batch or None): qty} for non-zero balances.

	Non-batched items from the Bin (a Stock Reconciliation's ledger row
	carries the new balance in qty_after_transaction with actual_qty 0, so
	summing actual_qty misses every reconciliation). Batched items batch-wise
	from their Serial and Batch Entries (SLE.batch_no is empty on v16)."""
	batched = set(frappe.get_all("Item", filters={"name": ["in", items], "has_batch_no": 1}, pluck="name"))
	out = {}
	plain = [i for i in items if i not in batched]
	if plain:
		for r in frappe.db.sql(
			"""SELECT b.item_code, b.warehouse, b.actual_qty FROM `tabBin` b
			JOIN `tabWarehouse` w ON w.name = b.warehouse
			WHERE b.item_code IN %(items)s AND w.company = %(company)s AND b.actual_qty != 0""",
			{"items": tuple(plain), "company": company}, as_dict=True,
		):
			out[(r.item_code, r.warehouse, None)] = flt(r.actual_qty, 3)
	if batched:
		for r in frappe.db.sql(
			"""SELECT sle.item_code, sle.warehouse, sbe.batch_no, SUM(sbe.qty) AS qty
			FROM `tabStock Ledger Entry` sle
			JOIN `tabSerial and Batch Entry` sbe ON sbe.parent = sle.serial_and_batch_bundle
			WHERE sle.item_code IN %(items)s AND sle.company = %(company)s AND sle.is_cancelled = 0
			GROUP BY sle.item_code, sle.warehouse, sbe.batch_no""",
			{"items": tuple(batched), "company": company}, as_dict=True,
		):
			if abs(flt(r.qty)) > 0.001:
				out[(r.item_code, r.warehouse, r.batch_no)] = flt(r.qty, 3)
	return out


def outgrower_dry_mill():
	"""{item: kg} of outgrowers' parchment still at the dry mill."""
	from upande_coffee.upande_coffee.doctype.outturn_statement.outturn_statement import parchment_in

	out = {}
	for r in frappe.db.sql(
		"""SELECT i.parchment_type, SUM(i.qty_kg) AS kg FROM `tabCoffee Intake Item` i
		JOIN `tabCoffee Intake` c ON c.name = i.parent
		WHERE c.docstatus = 1 AND IFNULL(c.is_internal, 0) = 0 GROUP BY i.parchment_type""",
		as_dict=True,
	):
		item = parchment.item_for(r.parchment_type)
		out[item] = out.get(item, 0) + flt(r.kg)
	for name in frappe.db.sql_list(
		"""SELECT os.name FROM `tabOutturn Statement` os
		JOIN `tabSales Order` so ON so.name = os.custom_source_sales_order
		JOIN `tabCustomer` cu ON cu.name = so.customer
		WHERE os.docstatus = 1 AND IFNULL(cu.is_internal_customer, 0) = 0"""
	):
		for item, kg in parchment_in(frappe.get_doc("Outturn Statement", name)).items():
			out[item] = out.get(item, 0) - kg
	return {k: flt(v, 3) for k, v in out.items() if v > 0.001}


# ── the reconciliation ─────────────────────────────────────────────────────


def plan(targets, company, keep_outgrower=True):
	"""Lines (item, warehouse, batch, system, count) for every coffee balance."""
	s = frappe.get_cached_doc("Coffee Settings")
	targets = dict(targets)
	if keep_outgrower:
		for item, kg in outgrower_dry_mill().items():
			key = (item, s.dry_mill_warehouse)
			targets[key] = flt(targets.get(key, 0) + kg, 3)

	current = current_balances(coffee_items(), company)
	lines = []
	seen = set()
	for (item, wh, batch), qty in sorted(current.items(), key=lambda x: (x[0][0], x[0][1], x[0][2] or "")):
		# a batched item's count is set on its first batch; other batches go to 0
		key = (item, wh)
		count = targets.get(key, 0) if key not in seen else 0
		seen.add(key)
		lines.append({"item": item, "warehouse": wh, "batch": batch, "system": qty, "count": count})
	for (item, wh), kg in sorted(targets.items()):
		if (item, wh) not in seen:
			lines.append({"item": item, "warehouse": wh, "batch": None, "system": 0, "count": kg})
	return [l for l in lines if abs(l["system"] - l["count"]) > 0.001]


def _post(lines, company, posting_date, posting_time, remarks):
	s = frappe.get_cached_doc("Coffee Settings")
	# a lot held for a buyer cannot be counted down out of the estate store
	from upande_coffee.api.contractapi import held_lots_message

	msg = held_lots_message([l["batch"] for l in lines
		if l["batch"] and l["warehouse"] == s.milled_store_warehouse and l["count"] < l["system"]])
	if msg:
		frappe.throw(msg)
	sr = frappe.new_doc("Stock Reconciliation")
	sr.company = company
	sr.purpose = "Stock Reconciliation"
	sr.posting_date = posting_date
	sr.posting_time = posting_time
	sr.set_posting_time = 1
	sr.cost_center = s.get("stock_cost_center") or frappe.get_cached_value("Company", company, "cost_center")
	account = s.get("stock_adjustment_account") or frappe.get_cached_value(
		"Company", company, "stock_adjustment_account")
	if account:
		sr.expense_account = account
	sr.remarks = remarks
	for l in lines:
		batched = frappe.db.get_value("Item", l["item"], "has_batch_no")
		if batched and not l["batch"]:
			if not l["count"]:
				continue
			l["batch"] = _opening_batch(l["item"], posting_date)
		row = {
			"item_code": l["item"],
			"warehouse": l["warehouse"],
			"qty": l["count"],
			"valuation_rate": 0,
			"allow_zero_valuation_rate": 1,
		}
		if batched:
			row.update(batch_no=l["batch"], use_serial_batch_fields=1)
		sr.append("items", row)
	sr.insert(ignore_permissions=True)
	sr.submit()
	return sr.name


def _opening_batch(item, posting_date):
	name = f"COFFEE-COUNT-{getdate(posting_date)}"
	if not frappe.db.exists("Batch", name):
		frappe.get_doc({"doctype": "Batch", "batch_id": name, "item": item}).insert(ignore_permissions=True)
	return name


def mark_open_drying_assignments():
	"""Open Drying Assignments are already on the tables in the count: mark them
	loaded (no load entry), so removing them later takes from the tables
	instead of loading them a second time."""
	names = frappe.get_all(
		"Drying Assignment",
		filters={"docstatus": 0, "tables_loaded": 0},
		pluck="name",
	)
	for n in names:
		frappe.db.set_value("Drying Assignment", n, "tables_loaded", 1, update_modified=False)
	return names


def open_drying_by_type():
	"""Wet kg by parchment type on open Drying Assignments (to compare with the sheet)."""
	out = {}
	for r in frappe.db.sql(
		"""SELECT dte.coffee_type, SUM(dte.debes_quantity) AS debes FROM `tabDrying Table Entry` dte
		JOIN `tabDrying Assignment` da ON da.name = dte.parent
		WHERE da.docstatus = 0 AND IFNULL(dte.moved_to_bin, 0) = 0 GROUP BY dte.coffee_type""",
		as_dict=True,
	):
		ptype = parchment.parchment_type_for(r.coffee_type, throw=False) or r.coffee_type
		out[ptype] = out.get(ptype, 0) + flt(r.debes)
	return out


def run(path, sheet="DEC", posting_date=None, posting_time="23:59:00", company=None, apply=0,
		keep_outgrower=1, issue_from=None):
	company = company or frappe.db.get_value(
		"Warehouse", frappe.get_cached_doc("Coffee Settings").wet_mill_warehouse, "company")
	posting_date = posting_date or nowdate()
	counts = read_sheet(path, sheet)
	if isinstance(issue_from, str):
		issue_from = json.loads(issue_from)
	targets, issued = sheet_targets(counts, company, issue_from)
	lines = plan(targets, company, keep_outgrower=int(keep_outgrower))

	print(f"Sheet {sheet}: issue to mill {counts['issue_to_mill']:,.0f} kg taken from "
		+ ", ".join(f"BIN {n} ({kg:,.0f})" for n, kg in issued))
	open_debes = open_drying_by_type()
	sheet_debes = {t: c["tables_debes"] for t, c in counts["types"].items()}
	print("Debes on tables  sheet vs open Drying Assignments:")
	for t in sorted(set(open_debes) | set(sheet_debes)):
		print(f"  {t:10} sheet {sheet_debes.get(t, 0):>8,.0f}   system {open_debes.get(t, 0):>8,.0f}")
	print(f"\n{'item':32} {'warehouse':30} {'batch':26} {'system':>12} {'count':>12} {'change':>12}")
	for l in lines:
		print(f"{l['item'][:32]:32} {l['warehouse'][:30]:30} {(l['batch'] or '')[:26]:26} "
			f"{l['system']:>12,.1f} {l['count']:>12,.1f} {l['count'] - l['system']:>+12,.1f}")
	totals = {}
	for (item, wh), kg in targets.items():
		totals[wh] = totals.get(wh, 0) + kg
	print("\nCount by warehouse: " + ", ".join(f"{w} {kg:,.0f}" for w, kg in sorted(totals.items())))

	if not int(apply):
		print(f"\nDRY RUN: {len(lines)} line(s) would change. Re-run with 'apply': 1 to post.")
		return {"lines": lines, "issued": issued}
	if not lines:
		print("Nothing to change.")
		return {"lines": [], "issued": issued}
	name = _post(lines, company, posting_date, posting_time,
		f"Coffee stock set to the factory count (stocks sheet, {sheet} tab).")
	marked = mark_open_drying_assignments()
	frappe.db.commit()
	print(f"\nPosted {name}; {len(marked)} open Drying Assignment(s) marked as already on the tables.")
	return {"reconciliation": name, "lines": lines, "issued": issued, "marked": marked}
