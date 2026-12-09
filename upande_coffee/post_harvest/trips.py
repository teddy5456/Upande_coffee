# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Weighbridge trips into the dry mill (Coffee Intake rows).

A row with a gross weight is a weighed trip: gross is the weighbridge weight
with the bags, tare = bags x the empty-bag weight (Coffee Settings), net =
gross - tare. For estate coffee the bin gives up what the books say it holds,
at most the net, unless the bin is now empty; the difference between the net
weighed and what the books gave is a gain or loss, booked at the dry mill.
A row without a gross weight posts its kg exactly as before."""

import frappe
from frappe import _
from frappe.utils import flt, getdate, nowtime, today

from upande_coffee.stock import apply_coffee_defaults


def bag_tare():
	v = frappe.db.get_single_value("Coffee Settings", "bag_tare_kg")
	return 0.6 if v is None else flt(v)


def _item(row):
	from upande_coffee import parchment

	return parchment.item_for(row.parchment_type)


def posting_time(intake):
	"""One time for a trip's transfer and its gain/loss: now for today's trip,
	late in the day for a backdated one."""
	if not intake.posting_date or getdate(intake.posting_date) >= getdate(today()):
		return intake.__dict__.setdefault("_trip_time", nowtime())
	return "22:00:00"


def _generic_held(warehouse):
	item = frappe.db.get_single_value("Coffee Settings", "parchment_item")
	return _held(item, warehouse) if item else 0


def _held(item, warehouse):
	return flt(frappe.db.get_value("Bin", {"item_code": item, "warehouse": warehouse}, "actual_qty"), 3)


def compute_rows(intake):
	tare_kg = bag_tare()
	taken = {}  # (item, bin) -> kg already given to earlier rows of this intake
	warnings = []
	for row in intake.items:
		if not flt(row.gross_kg):
			row.tare_kg = row.net_kg = row.book_kg = row.gain_loss_kg = 0
			continue
		row.tare_kg = flt(int(row.bags or 0) * tare_kg, 3)
		row.net_kg = flt(flt(row.gross_kg) - row.tare_kg, 3)
		if row.net_kg <= 0:
			frappe.throw(_("Row {0}: the bags weigh more than the coffee ({1} bags x {2} kg = {3} kg, gross {4} kg).").format(
				row.idx, int(row.bags or 0), tare_kg, row.tare_kg, flt(row.gross_kg)))
		if intake.is_internal and row.source_warehouse:
			item = _item(row)
			key = (item, row.source_warehouse)
			generic = _generic_held(row.source_warehouse)
			if generic > 0.001:
				frappe.throw(_("Row {0}: {1} still holds {2} kg of parchment with no grade in the books. "
					"Run the stock reset before weighing coffee out of it, or the trip would book coffee "
					"the books do not have.").format(row.idx, row.source_warehouse, flt(generic, 1)))
			held = max(0, _held(item, row.source_warehouse) - taken.get(key, 0))
			if held <= 0.001:
				frappe.throw(_("Row {0}: the books say {1} holds no {2}. Check the bin and the type.").format(
					row.idx, row.source_warehouse, row.parchment_type))
			book = held if row.empty_bin else min(row.net_kg, held)
			row.book_kg = flt(book, 3)
			over = row.net_kg > held + 0.001
			row.gain_loss_kg = flt(row.net_kg - row.book_kg, 3) if (row.empty_bin or over) else 0
			taken[key] = taken.get(key, 0) + row.book_kg
			if over and not row.empty_bin:
				warnings.append(_("Row {0}: weighed {1} kg but the books say {2} holds {3} kg; the {4} kg extra is booked as a gain.").format(
					row.idx, row.net_kg, row.source_warehouse, flt(held, 1), flt(row.gain_loss_kg, 1)))
		else:
			row.book_kg = row.net_kg
			row.gain_loss_kg = 0
		row.qty_kg = row.book_kg
	if warnings:
		frappe.msgprint("<br>".join(warnings), title=_("Bin weighed more than the books"), indicator="orange")


def has_gain_loss(intake):
	return any(abs(flt(r.gain_loss_kg)) > 0.0005 for r in intake.items)


def post_gain_loss(intake):
	"""Book each row's gain (Material Receipt) or loss (Material Issue) at the dry mill."""
	from upande_coffee.upande_coffee.doctype.outturn_statement.outturn_statement import _allocate_batches

	dry = frappe.db.get_single_value("Coffee Settings", "dry_mill_warehouse")
	made = []
	for purpose, sign in (("Material Receipt", 1), ("Material Issue", -1)):
		rows = [r for r in intake.items if sign * flt(r.gain_loss_kg) > 0.0005]
		if not rows:
			continue
		se = frappe.new_doc("Stock Entry")
		se.stock_entry_type = purpose
		se.company = intake.company or frappe.db.get_value("Sales Order", intake.sales_order, "company")
		se.posting_date = intake.posting_date
		se.set_posting_time = 1
		se.posting_time = posting_time(intake)
		se.remarks = _("Coffee intake {0}: weighbridge {1} against the bin's book balance").format(
			intake.name, _("gain") if sign > 0 else _("loss"))
		for r in rows:
			item, kg = _item(r), abs(flt(r.gain_loss_kg, 3))
			batched = bool(frappe.db.get_value("Item", item, "has_batch_no"))
			if sign > 0:
				parts = [(intake._ensure_intake_batch(item, r.parchment_type) if batched else None, kg)]
			else:
				parts = _allocate_batches(item, dry, kg) if batched else [(None, kg)]
			for batch_no, qty in parts:
				d = {"item_code": item, "qty": qty, "uom": "Kg", "stock_uom": "Kg", "conversion_factor": 1,
					"allow_zero_valuation_rate": 1, ("t_warehouse" if sign > 0 else "s_warehouse"): dry,
					"description": _("Bin {0}: weighed {1} kg, books gave {2} kg").format(r.source_warehouse, r.net_kg, r.book_kg)}
				if batch_no:
					d.update(batch_no=batch_no, use_serial_batch_fields=1)
				se.append("items", d)
		apply_coffee_defaults(se)
		se.insert(ignore_permissions=True)
		se.submit()
		made.append(se.name)
	if made:
		intake.db_set("gain_loss_stock_entry", ", ".join(made), update_modified=False)
	return made


def cancel_gain_loss(intake):
	for name in [n.strip() for n in (intake.get("gain_loss_stock_entry") or "").split(",") if n.strip()]:
		if frappe.db.exists("Stock Entry", name):
			se = frappe.get_doc("Stock Entry", name)
			if se.docstatus == 1:
				se.cancel()
	intake.db_set("gain_loss_stock_entry", None, update_modified=False)


def order_totals(sales_order):
	r = frappe.db.sql("""select count(distinct c.name) trips,
			coalesce(sum(case when i.net_kg > 0 then i.net_kg else i.qty_kg end), 0) net,
			coalesce(sum(i.gain_loss_kg), 0) gl,
			coalesce(sum(i.gross_kg), 0) gross, coalesce(sum(i.bags), 0) bags
		from `tabCoffee Intake` c join `tabCoffee Intake Item` i on i.parent = c.name
		where c.sales_order = %s and c.docstatus = 1""", sales_order, as_dict=True)[0]
	return r


def refresh_order(sales_order):
	if not sales_order or not frappe.db.has_column("Sales Order", "custom_trips"):
		return
	t = order_totals(sales_order)
	frappe.db.set_value("Sales Order", sales_order, {"custom_trips": t.trips,
		"custom_net_received_kg": flt(t.net, 3), "custom_gain_loss_kg": flt(t.gl, 3)}, update_modified=False)
