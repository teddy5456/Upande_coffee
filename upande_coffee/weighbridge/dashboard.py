# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Data for /coffee-weighbridge: what crossed the bridge, what still needs
allocating, and how the weighed kg moved through the coffee stages."""

import frappe
from frappe import _
from frappe.utils import add_days, flt, getdate, now_datetime

from upande_coffee.weighbridge.setup import ALLOCATOR_ROLES

VIEW_ROLES = set(ALLOCATOR_ROLES) | {"Weighbridge Supervisor", "System Manager", "Coffee Harvest User"}

# Stage order on the flow strip; keyed by allocation handler.
STAGES = (
	("Coffee Cherry Intake", "Cherry in"),
	("Coffee Drying Removal", "Tables → bins"),
	("Coffee Internal Intake", "Bins → dry mill"),
	("Coffee Outgrower Intake", "Outgrower parchment"),
	("Coffee Dispatch", "Clean coffee out"),
)


def _check():
	if not VIEW_ROLES & set(frappe.get_roles()):
		raise frappe.PermissionError(_("You need a coffee or weighbridge role to open this dashboard."))


@frappe.whitelist()
def get_dashboard(from_date=None, to_date=None):
	_check()
	today = getdate()
	to_date = getdate(to_date) if to_date else today
	from_date = getdate(from_date) if from_date else add_days(to_date, -6)
	week_start = add_days(today, -today.weekday())

	coffee_types = {
		r.name: r for r in frappe.get_all(
			"Weighbridge Load Type",
			filters={"allocation_handler": ["like", "Coffee %"]},
			fields=["name", "allocation_handler", "direction", "color", "active"],
		)
	}
	names = list(coffee_types) or ["__none__"]
	tickets = frappe.get_all(
		"Weighbridge Ticket",
		filters={"load_type": ["in", names], "status": "Valid", "posting_date": [">=", min(from_date, week_start)]},
		fields=["name", "posting_date", "load_type", "net_kg", "allocation_status"],
	)

	by_lt = []
	for name, lt in sorted(coffee_types.items(), key=lambda kv: [s[0] for s in STAGES].index(kv[1].allocation_handler)
			if kv[1].allocation_handler in dict(STAGES) else 99):
		rows = [t for t in tickets if t.load_type == name]
		by_lt.append({
			"load_type": name,
			"direction": lt.direction,
			"color": lt.color,
			"handler": lt.allocation_handler,
			"today_kg": flt(sum(t.net_kg for t in rows if getdate(t.posting_date) == today), 1),
			"today_tickets": sum(1 for t in rows if getdate(t.posting_date) == today),
			"week_kg": flt(sum(t.net_kg for t in rows if getdate(t.posting_date) >= week_start), 1),
			"range_kg": flt(sum(t.net_kg for t in rows if from_date <= getdate(t.posting_date) <= to_date), 1),
		})

	stages = []
	for handler, label in STAGES:
		kg = sum(r["range_kg"] for r in by_lt if r["handler"] == handler)
		stages.append({"handler": handler, "label": label, "kg": flt(kg, 1)})

	queue = frappe.get_all(
		"Weighbridge Ticket",
		filters={"load_type": ["in", names], "status": "Valid", "allocation_status": "To Allocate"},
		fields=["name as ticket_no", "created_at", "load_type", "vehicle", "party", "party_name", "net_kg", "weighbridge"],
		order_by="created_at asc",
		limit=200,
	)
	now = now_datetime()
	for q in queue:
		q["age_hours"] = flt((now - q.created_at).total_seconds() / 3600, 1) if q.created_at else None
		q["created_at"] = str(q.created_at) if q.created_at else None

	flags = frappe.get_all(
		"Weighbridge Ticket",
		filters={"load_type": ["in", names], "allocation_flag": ["is", "set"]},
		fields=["name as ticket_no", "allocation_flag", "allocation_name", "net_kg", "void_reason"],
		order_by="modified desc",
		limit=50,
	)
	differences = frappe.get_all(
		"Coffee Weighbridge Allocation",
		filters={"docstatus": 1, "posting_date": ["between", [from_date, to_date]], "difference_kg": ["!=", 0]},
		fields=["name", "ticket", "handler", "net_kg", "allocated_kg", "difference_kg", "difference_reason"],
		order_by="posting_date desc",
		limit=50,
	)
	cherry = frappe.db.sql(
		"""
		select hp.name, hp.date, hp.total_buckets, hp.total_weight_kg, hp.received_bucket_count, hp.weighbridge_ticket,
			hp.workflow_state
		from `tabHarvest Pickup` hp
		where hp.weighbridge_ticket is not null and hp.weighbridge_ticket != '' and hp.date between %s and %s
		order by hp.date desc, hp.name desc limit 50
		""",
		(from_date, to_date),
		as_dict=True,
	)
	for c in cherry:
		c["kg_per_bucket"] = flt(c.total_weight_kg / c.total_buckets, 2) if c.total_buckets else None
		c["date"] = str(c.date)

	bridges = frappe.get_all(
		"Weighbridge",
		filters={"active": 1},
		fields=["name", "title", "last_seen", "outbox_pending", "waiting_vehicles", "app_version"],
	)
	for b in bridges:
		b["last_seen"] = str(b.last_seen) if b.last_seen else None

	return {
		"from_date": str(from_date),
		"to_date": str(to_date),
		"bridges": bridges,
		"by_load_type": by_lt,
		"stages": stages,
		"queue": queue,
		"flags": flags,
		"differences": differences,
		"cherry": cherry,
		"server_time": str(now),
	}
