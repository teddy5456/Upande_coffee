# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""What a weighed coffee load is allocated to.

Every load movement crosses the weighbridge, so a ticket's net is the
quantity of record for that stage. Allocation fills the existing coffee
document with the ticket's kg and moves its workflow; that document keeps
posting the stock itself. The one Stock Entry made here is Bin → bin, which
has no coffee document of its own.

Each handler: validate(alloc, ticket) -> sets alloc.allocated_kg, on_submit(alloc), on_cancel(alloc).
"""

import json

import frappe
from frappe import _
from frappe.model.workflow import get_transitions, get_workflow
from frappe.utils import add_days, cint, flt, getdate

from upande_coffee import parchment

OPEN_PICKUP_STATES = ("Draft", "Pending Weigh Approval")


def _move_pickup(hp, action):
	"""Run a Harvest Pickup workflow transition for the allocator. The session
	user must still hold the transition's role, but the save is part of the
	allocation, so it does not also need Harvest Pickup write (Coffee Receiver
	has none)."""
	workflow = get_workflow(hp.doctype)
	transition = next((t for t in get_transitions(hp, workflow) if t.action == action), None)
	if not transition:
		frappe.throw(_("{0}: you cannot {1} it from {2}.").format(hp.name, action, hp.workflow_state))
	hp.set(workflow.workflow_state_field, transition.next_state)
	hp.flags.ignore_permissions = True
	hp.flags.weighbridge_allocation = True
	hp.save()


def guard_pickup_moves(doc, method=None):
	"""Harvest Pickup validate: a pickup weighed by ticket only moves in or out of
	Weighed through its allocation (submit / cancel), never by its own buttons,
	or the pickup, the allocation and the ticket fall out of step."""
	if doc.flags.weighbridge_allocation:
		return
	before = doc.get_doc_before_save()
	if not before or before.workflow_state == doc.workflow_state:
		return
	ticket = doc.get("weighbridge_ticket") or before.get("weighbridge_ticket")
	if ticket and "Weighed" in (before.workflow_state, doc.workflow_state) and doc.workflow_state != "Received":
		frappe.throw(_("{0} is weighed by ticket {1}. Change it through the ticket's allocation (cancel it to unweigh).").format(
			doc.name, ticket))


def _check_allocator():
	from upande_coffee.weighbridge.setup import ALLOCATOR_ROLES

	if not (set(ALLOCATOR_ROLES) | {"System Manager"}) & set(frappe.get_roles()):
		raise frappe.PermissionError(_("Only the coffee office can allocate weighbridge tickets."))


# ── Cherry → Harvest Pickup ─────────────────────────────────────────────────
class CherryIntake:
	"""One truck trip carries one or more pickups (one trip per pickup). The
	ticket net is split over the pickups' block rows and the pickups move to
	Weighed; Receive then books the ticket kg into the wet mill."""

	@staticmethod
	def validate(alloc, ticket):
		if not alloc.rows:
			frappe.throw(_("Add the Harvest Pickup(s) this truck carried."))
		earliest = add_days(getdate(ticket.posting_date), -1)
		seen_rows = set()
		pickups = {}
		for row in alloc.rows:
			if not row.harvest_pickup:
				frappe.throw(_("Row {0}: choose the Harvest Pickup.").format(row.idx))
			hp = pickups.get(row.harvest_pickup) or frappe.get_doc("Harvest Pickup", row.harvest_pickup)
			pickups[hp.name] = hp
			if not row.pickup_row:
				if len(hp.block_pickups) != 1:
					frappe.throw(_("Row {0}: {1} has several blocks; use Propose split.").format(row.idx, hp.name))
				row.pickup_row = hp.block_pickups[0].name
			detail = next((d for d in hp.block_pickups if d.name == row.pickup_row), None)
			if not detail:
				frappe.throw(_("Row {0}: block row not found on {1}.").format(row.idx, hp.name))
			if row.pickup_row in seen_rows:
				frappe.throw(_("Row {0}: that block of {1} is listed twice.").format(row.idx, hp.name))
			seen_rows.add(row.pickup_row)
			row.block, row.buckets = detail.block, cint(detail.bucket_count)
			if flt(row.qty_kg) <= 0:
				frappe.throw(_("Row {0}: kg must be above zero.").format(row.idx))
		for hp in pickups.values():
			if hp.docstatus != 0 or hp.workflow_state not in OPEN_PICKUP_STATES:
				frappe.throw(_("{0} is {1}; only Draft or Pending Weigh Approval pickups can take a ticket.").format(hp.name, hp.workflow_state))
			if hp.weighbridge_ticket and hp.weighbridge_ticket != ticket.name:
				frappe.throw(_("{0} is already weighed on ticket {1}.").format(hp.name, hp.weighbridge_ticket))
			if not (earliest <= getdate(hp.date) <= getdate(ticket.posting_date)):
				frappe.throw(_("{0} is dated {1}; the truck was weighed on {2}.").format(hp.name, hp.date, ticket.posting_date))
			missing = [d.idx for d in hp.block_pickups if d.name not in seen_rows]
			if missing:
				frappe.throw(_("{0}: every block row must get its share of the weight (missing rows {1}).").format(
					hp.name, ", ".join(map(str, missing))))
		alloc.allocated_kg = flt(sum(flt(r.qty_kg) for r in alloc.rows), 3)

	@staticmethod
	def on_submit(alloc):
		by_pickup = {}
		for row in alloc.rows:
			by_pickup.setdefault(row.harvest_pickup, []).append(row)
		for name, rows in by_pickup.items():
			for row in rows:
				frappe.db.set_value("Harvest Pickup Detail", row.pickup_row, "weight_kg", flt(row.qty_kg, 3), update_modified=False)
			frappe.db.set_value("Harvest Pickup", name, "weighbridge_ticket", alloc.ticket, update_modified=False)
			_move_pickup(frappe.get_doc("Harvest Pickup", name), "Weigh by Ticket")

	@staticmethod
	def on_cancel(alloc):
		for name in dict.fromkeys(r.harvest_pickup for r in alloc.rows):
			hp = frappe.get_doc("Harvest Pickup", name)
			if hp.docstatus != 0 or hp.workflow_state != "Weighed" or hp.weighbridge_ticket != alloc.ticket:
				frappe.throw(_("{0} has moved on ({1}); it can no longer be un-weighed.").format(name, hp.workflow_state))
			_move_pickup(hp, "Unweigh")
			for d in hp.block_pickups:
				frappe.db.set_value("Harvest Pickup Detail", d.name, "weight_kg", 0, update_modified=False)
			frappe.db.set_value("Harvest Pickup", name, {"weighbridge_ticket": None, "total_weight_kg": 0}, update_modified=False)


@frappe.whitelist()
def propose_cherry_split(ticket, pickups):
	"""Split the ticket net over the pickups' block rows by bucket share."""
	_check_allocator()
	if isinstance(pickups, str):
		pickups = json.loads(pickups)
	return _split_rows(flt(frappe.db.get_value("Weighbridge Ticket", ticket, "net_kg")), pickups)


def _split_rows(net, pickups):
	"""Allocation rows for `net` kg over the pickups' block rows by bucket share.
	Whole kg; the last row takes the rounding remainder."""
	rows = []
	for name in pickups or []:
		hp = frappe.get_doc("Harvest Pickup", name)
		for d in hp.block_pickups:
			rows.append({"harvest_pickup": hp.name, "pickup_row": d.name, "block": d.block, "buckets": cint(d.bucket_count)})
	total = sum(r["buckets"] for r in rows)
	given = 0
	for i, r in enumerate(rows):
		if i == len(rows) - 1:
			r["qty_kg"] = flt(net - given, 3)
		else:
			r["qty_kg"] = round(net * r["buckets"] / total) if total else round(net / len(rows))
			given += r["qty_kg"]
	return rows


@frappe.whitelist()
def candidate_pickups(ticket):
	"""Pickups a cherry ticket can be allocated to: open, unweighed, same day or the day before."""
	_check_allocator()
	date = getdate(frappe.db.get_value("Weighbridge Ticket", ticket, "posting_date"))
	return frappe.get_all(
		"Harvest Pickup",
		filters={
			"docstatus": 0,
			"workflow_state": ["in", OPEN_PICKUP_STATES],
			"date": ["between", [add_days(date, -1), date]],
			"weighbridge_ticket": ["is", "not set"],
		},
		fields=["name", "date", "total_buckets", "tractor", "workflow_state"],
		order_by="date desc, name desc",
	)


# ── Tables → bins: Drying Assignment removals ───────────────────────────────
class DryingRemoval:
	@staticmethod
	def validate(alloc, ticket):
		if not alloc.drying_assignment:
			frappe.throw(_("Choose the Drying Assignment the coffee came off."))
		da = frappe.get_doc("Drying Assignment", alloc.drying_assignment)
		if da.docstatus != 0:
			frappe.throw(_("{0} is already submitted.").format(da.name))
		if da.removal_mode and da.removal_mode != "Per Coffee Type":
			frappe.throw(_("{0} uses removal mode {1}; set it to Per Coffee Type to take weighbridge loads.").format(da.name, da.removal_mode))
		if not alloc.rows:
			frappe.throw(_("Add the coffee type, kg and target bin."))
		# Same rule the DA applies when it is submitted: only types that went on its tables come off them.
		loaded = {parchment.parchment_type_for(r.coffee_type) for r in da.table_assignments
			if r.coffee_type and flt(r.debes_quantity)}
		for row in alloc.rows:
			if not (row.coffee_type and row.warehouse and flt(row.qty_kg) > 0):
				frappe.throw(_("Row {0}: coffee type, kg and target bin are all needed.").format(row.idx))
			if parchment.parchment_type_for(row.coffee_type) not in loaded:
				frappe.throw(_("Row {0}: no {1} was put on {2}'s tables.").format(row.idx, row.coffee_type, da.name))
		alloc.allocated_kg = flt(sum(flt(r.qty_kg) for r in alloc.rows), 3)

	@staticmethod
	def on_submit(alloc):
		da = frappe.get_doc("Drying Assignment", alloc.drying_assignment)
		da.removal_mode = "Per Coffee Type"
		for row in alloc.rows:
			da.append("type_removals", {"coffee_type": row.coffee_type, "final_weight_kg": flt(row.qty_kg, 3),
				"target_bin": row.warehouse, "weighbridge_ticket": alloc.ticket})
		da.flags.ignore_permissions = True
		# A type can need several trips, so the office ticks "Last load" on the final
		# one. Only then, and only once every type that went on the tables has come
		# off, is the assignment done; its own submit checks still run and post
		# tables → bins. Unticked, it stays open (closed by hand, as before).
		if cint(alloc.get("last_load")) and DryingRemoval._all_off(da):
			da.drying_status = "Completed"
			da.completed_drying = 1
			da.submit()
		else:
			da.save()
			if cint(alloc.get("last_load")):
				frappe.msgprint(_("{0} stays open: not every coffee type on its tables has been taken off yet.").format(
					da.name), indicator="orange", alert=True)

	@staticmethod
	def _all_off(da):
		# By parchment type, not stock item: two types can share one item (both
		# on the Coffee Settings fallback), and one of them off is not both.
		loaded = {parchment.parchment_type_for(r.coffee_type) for r in da.table_assignments
			if r.coffee_type and flt(r.debes_quantity)}
		removed = {parchment.parchment_type_for(r.coffee_type, throw=False) for r in da.type_removals
			if r.coffee_type and flt(r.final_weight_kg) > 0}
		return bool(loaded) and loaded <= removed

	@staticmethod
	def on_cancel(alloc):
		da = frappe.get_doc("Drying Assignment", alloc.drying_assignment)
		if da.docstatus == 2:
			return  # cancelled: its own cancel already took the coffee back off the bins
		if da.docstatus == 1:
			frappe.throw(_("{0} is submitted; cancel it first.").format(da.name))
		da.set("type_removals", [r for r in da.type_removals if r.weighbridge_ticket != alloc.ticket])
		da.flags.ignore_permissions = True
		da.save()


# ── Parchment → Coffee Intake (estate bins or outgrower) ────────────────────
class _Intake:
	internal = 0

	@classmethod
	def validate(cls, alloc, ticket):
		if not alloc.sales_order:
			frappe.throw(_("Choose the Sales Order (outturn) this parchment belongs to."))
		so_customer = frappe.db.get_value("Sales Order", alloc.sales_order, "customer")
		if not cls.internal and ticket.party and ticket.party != so_customer:
			frappe.throw(_("Sales Order {0} is for {1}, but the ticket's party is {2}.").format(alloc.sales_order, so_customer, ticket.party))
		if not alloc.rows:
			frappe.throw(_("Add the parchment item and kg."))
		for row in alloc.rows:
			if not (row.parchment_type and flt(row.qty_kg) > 0):
				frappe.throw(_("Row {0}: parchment item and kg are needed.").format(row.idx))
			if cls.internal and not row.warehouse:
				frappe.throw(_("Row {0}: choose the bin the parchment came out of.").format(row.idx))
		alloc.allocated_kg = flt(sum(flt(r.qty_kg) for r in alloc.rows), 3)

	@classmethod
	def on_submit(cls, alloc):
		so = frappe.db.get_value("Sales Order", alloc.sales_order, ["customer", "company"], as_dict=True)
		intake = frappe.get_doc(
			{
				"doctype": "Coffee Intake",
				"sales_order": alloc.sales_order,
				"customer": so.customer,
				"company": so.company,
				"is_internal": cls.internal,
				"posting_date": alloc.posting_date,
				"weighbridge_ticket": alloc.ticket,
				"remarks": _("From weighbridge ticket {0} ({1})").format(alloc.ticket, alloc.name),
				"items": [
					# with bags the row's kg is the gross off the weighbridge; the intake works out the net
					{"parchment_type": r.parchment_type, "qty_kg": flt(r.qty_kg, 3),
						"gross_kg": flt(r.qty_kg, 3) if r.get("bags") else 0, "bags": r.get("bags") or 0,
						"source_warehouse": r.warehouse if cls.internal else None}
					for r in alloc.rows
				],
			}
		)
		intake.insert(ignore_permissions=True)
		alloc.db_set("coffee_intake", intake.name)
		# A trip allocated by itself off the PC posts at once; the office's own
		# allocations keep the draft for it to check, as before.
		if cint(alloc.auto_allocated):
			intake.submit()

	@classmethod
	def on_cancel(cls, alloc):
		name = alloc.coffee_intake
		if not name or not frappe.db.exists("Coffee Intake", name):
			return
		intake = frappe.get_doc("Coffee Intake", name)
		if intake.docstatus == 1:
			# Posted: cancel it (its stock entry and any gain/loss are reversed)
			# and keep it, cancelled, as the record of what moved and back.
			intake.flags.ignore_permissions = True
			intake.cancel()
			return
		if intake.docstatus == 0:
			# the office's draft was never posted: it goes, as before
			alloc.db_set("coffee_intake", None)
			frappe.delete_doc("Coffee Intake", name, ignore_permissions=True, force=True)


class InternalIntake(_Intake):
	internal = 1


class OutgrowerIntake(_Intake):
	internal = 0


# ── Clean coffee out → Delivery Note ────────────────────────────────────────
class Dispatch:
	"""DN qty stays bag-based (bags × bag weight + pockets). The bridge checks it."""

	@staticmethod
	def validate(alloc, ticket):
		if not alloc.delivery_note:
			frappe.throw(_("Choose the Delivery Note this truck carried."))
		dn = frappe.get_doc("Delivery Note", alloc.delivery_note)
		if dn.docstatus == 2:
			frappe.throw(_("{0} is cancelled.").format(dn.name))
		if ticket.party and ticket.party != dn.customer:
			frappe.throw(_("{0} is for {1}, but the ticket's customer is {2}.").format(dn.name, dn.customer, ticket.party))
		# one weighing per truck: a second ticket would replace the first on the note and both would count as used
		other = frappe.db.get_value("Coffee Weighbridge Allocation", {"delivery_note": dn.name, "docstatus": 1,
			"name": ["!=", alloc.name or ""], "ticket": ["!=", alloc.ticket]}, ["name", "ticket"], as_dict=True)
		if other:
			frappe.throw(_("{0} was already weighed out on ticket {1} ({2}). Cancel that allocation first if this ticket is the right one.").format(
				dn.name, other.ticket, other.name))
		alloc.set("rows", [])
		alloc.allocated_kg = flt(sum(flt(i.qty) for i in dn.items), 3)
		net = flt(alloc.net_kg)
		pct = abs(net - alloc.allocated_kg) / net * 100 if net else 0
		tol = flt(frappe.db.get_single_value("Coffee Settings", "dispatch_tolerance_pct")) or 2
		if pct > tol and not (alloc.difference_reason or "").strip():
			frappe.throw(
				_("The truck carried {0} kg net but {1} has {2} kg ({3}% off, tolerance {4}%). Give a reason.").format(
					net, dn.name, alloc.allocated_kg, flt(pct, 1), tol)
			)

	@staticmethod
	def on_submit(alloc):
		frappe.db.set_value("Delivery Note", alloc.delivery_note, "weighbridge_ticket", alloc.ticket, update_modified=False)

	@staticmethod
	def on_cancel(alloc):
		if frappe.db.get_value("Delivery Note", alloc.delivery_note, "weighbridge_ticket") == alloc.ticket:
			frappe.db.set_value("Delivery Note", alloc.delivery_note, "weighbridge_ticket", None, update_modified=False)


# ── Bin → bin ───────────────────────────────────────────────────────────────
class BinTransfer:
	"""Parchment moved between bins. One bin per trip each way, the whole net
	of one parchment type; posted as a Material Transfer from → to."""

	@staticmethod
	def validate(alloc, ticket):
		if len(alloc.rows) != 1:
			frappe.throw(_("Add one row: the parchment and the bin it came out of."))
		row = alloc.rows[0]
		if not (row.parchment_type and row.warehouse):
			frappe.throw(_("Row 1: parchment item and the bin it came out of are needed."))
		if not alloc.to_warehouse:
			frappe.throw(_("Choose the bin the parchment went into."))
		if alloc.to_warehouse == row.warehouse:
			frappe.throw(_("The parchment came out of and went into {0}; choose two different bins.").format(row.warehouse))
		kg = flt(alloc.net_kg, 3)
		if kg <= 0:
			frappe.throw(_("Ticket {0} weighed nothing.").format(ticket.name))
		from upande_coffee.post_harvest import bins

		bins.check_targets({(parchment.item_for(row.parchment_type), alloc.to_warehouse): kg})
		row.qty_kg = kg
		alloc.allocated_kg = kg

	@staticmethod
	def on_submit(alloc):
		from upande_coffee.post_harvest.trips import posting_time
		from upande_coffee.stock import apply_coffee_defaults

		row = alloc.rows[0]
		se = frappe.new_doc("Stock Entry")
		se.stock_entry_type = "Material Transfer"
		se.company = frappe.db.get_value("Warehouse", row.warehouse, "company")
		se.posting_date = alloc.posting_date or getdate()
		se.set_posting_time = 1
		se.posting_time = posting_time(alloc)
		se.remarks = _("Bin to bin: weighbridge ticket {0} ({1})").format(alloc.ticket, alloc.name)
		se.append("items", {"item_code": parchment.item_for(row.parchment_type), "qty": flt(alloc.allocated_kg, 3),
			"s_warehouse": row.warehouse, "t_warehouse": alloc.to_warehouse, "uom": "Kilogram",
			"allow_zero_valuation_rate": 1})
		apply_coffee_defaults(se)
		se.insert(ignore_permissions=True)
		se.submit()
		alloc.db_set("stock_entry", se.name)

	@staticmethod
	def on_cancel(alloc):
		if not (alloc.stock_entry and frappe.db.exists("Stock Entry", alloc.stock_entry)):
			return
		se = frappe.get_doc("Stock Entry", alloc.stock_entry)
		if se.docstatus == 1:
			se.flags.ignore_permissions = True
			se.cancel()


HANDLERS = {
	"Coffee Cherry Intake": CherryIntake,
	"Coffee Drying Removal": DryingRemoval,
	"Coffee Internal Intake": InternalIntake,
	"Coffee Outgrower Intake": OutgrowerIntake,
	"Coffee Dispatch": Dispatch,
	"Coffee Bin Transfer": BinTransfer,
}
# Handlers whose rows must add up to the ticket net (within Coffee Settings tolerance).
ROW_TOTAL_HANDLERS = {"Coffee Cherry Intake", "Coffee Drying Removal", "Coffee Internal Intake", "Coffee Outgrower Intake",
	"Coffee Bin Transfer"}
