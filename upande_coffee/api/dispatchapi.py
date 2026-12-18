# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Coffee dashboard → Dispatch: clean coffee leaving the mill, the step after milling.

Ready to dispatch: every milled (submitted) outturn with clean kg still in store, and
what to do next — a dispatch note back to an outgrower, a dispatch note of estate coffee
to a buyer (made in the editor, no price: accounts invoice it), or a contract truck on
Estate Sales for coffee held there for a buyer.
Dispatch notes: coffee Delivery Notes (stock rows tied to an outturn), drafts always,
submitted ones in the date range, with their truck details and weighbridge ticket.
Notes are made with journeyapi.make_note and submitted with journeyapi.submit_note,
the same calls the Outturn Journey uses; submitting needs the truck
(upande_coffee.dispatch.require_truck)."""

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate

from upande_coffee.api.journeyapi import _gone_by_outturn, _held_by_outturn, _internal
from upande_coffee.dispatch import missing_truck_details

TRUCK = ("vehicle_no", "driver_name", "custom_dispatch_permit", "custom_dispatch_destination", "custom_weighbridge_ticket_no")


def _coffee_notes(from_date=None, to_date=None):
	"""Coffee Delivery Notes: draft ones, and submitted ones posted in the range."""
	cond, args = "", {}
	if from_date:
		cond += " and (d.docstatus = 0 or d.posting_date >= %(f)s)"
		args["f"] = getdate(from_date)
	if to_date:
		cond += " and (d.docstatus = 0 or d.posting_date <= %(t)s)"
		args["t"] = getdate(to_date)
	extra = [f for f in TRUCK + ("weighbridge_ticket", "custom_dispatch_approval") if frappe.db.has_column("Delivery Note", f)]
	cols = "".join(f", d.{f}" for f in extra)
	rows = frappe.db.sql(f"""select d.name, d.docstatus, d.posting_date, d.customer, d.customer_name, d.owner,
			d.per_billed, d.grand_total, d.currency{cols},
			i.custom_outturn_number o, i.item_code, i.stock_qty, i.custom_no_of_bags bags, i.custom_no_of_pockets pockets
		from `tabDelivery Note` d join `tabDelivery Note Item` i on i.parent = d.name
		join `tabItem` it on it.name = i.item_code
		where d.docstatus < 2 and d.is_return = 0 and it.is_stock_item = 1
			and ifnull(i.custom_outturn_number, '') != ''{cond}
		order by d.docstatus, d.posting_date desc, d.name desc""", args, as_dict=True)
	notes = {}
	for r in rows:
		n = notes.get(r.name)
		if not n:
			n = notes[r.name] = frappe._dict({k: r.get(k) for k in ("name", "docstatus", "posting_date", "customer",
				"customer_name", "owner", "per_billed", "grand_total", "currency") + tuple(extra)})
			n.update(kg=0, bags=0, pockets=0, outturns=[], grades=[])
		n.kg += flt(r.stock_qty)
		n.bags += flt(r.bags)
		n.pockets += flt(r.pockets)
		if r.o not in n.outturns:
			n.outturns.append(r.o)
		g = (r.item_code or "").replace("Coffee Grade ", "")
		if g not in n.grades:
			n.grades.append(g)
	return list(notes.values())


def _grades_in_store(outturn, exclude_doc=None):
	"""Each undispatched grade of a submitted outturn with what the store really holds of it (by
	batch, else item balance), the same check the dispatch note makes. None when unreadable."""
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	from upande_coffee.api.deliverynoteapi import get_outturn_items
	from upande_coffee.ownership import store_for

	try:
		items = get_outturn_items(outturn, "Delivery Note", exclude_doc=exclude_doc)
	except Exception:
		return None
	out = []
	for g in items:
		owed = flt(g["remaining_kg"])
		wh = store_for(g["batch_id"], outturn)
		held = flt(get_batch_qty(batch_no=g["batch_id"], warehouse=wh)) if g["batch_id"] else flt(
			frappe.db.get_value("Bin", {"item_code": g["base_item_code"], "warehouse": wh}, "actual_qty"))
		out.append(frappe._dict(grade=g["grade"], item_code=g["base_item_code"], batch=g["batch_id"], warehouse=wh,
			total_kg=flt(g["total_kg"]), remaining_kg=owed, store_kg=max(min(owed, held), 0) if owed > 0 else 0,
			bag_kg=g["bag_kg"]))
	return out


def _in_store(outturn):
	"""(kg held in store, kg booked out but not found) over an outturn's undispatched grades."""
	grades = _grades_in_store(outturn)
	if grades is None:
		return None, None
	held = sum(g.store_kg for g in grades)
	return held, sum(g.remaining_kg for g in grades) - held


def _tickets(names):
	if not names or not frappe.db.exists("DocType", "Weighbridge Ticket"):
		return {}
	return {t.name: t for t in frappe.get_all("Weighbridge Ticket", filters={"name": ["in", list(names)]},
		fields=["name", "ticket_no", "net_kg", "gross_kg", "tare_kg", "vehicle", "driver", "second_time"])}


@frappe.whitelist()
def get_board(from_date=None, to_date=None, season=None):
	frappe.has_permission("Delivery Note", "read", throw=True)
	internal = _internal()
	# milled outturns and whose coffee they are
	ots = frappe.db.sql("""select os.name, os.outturn_number, os.creation, os.output_weight, os.parchment_weight,
			os.custom_source_sales_order so, os.outturn_type, os.linked_delivery_note,
			so.customer, so.customer_name
		from `tabOutturn Statement` os left join `tabSales Order` so on so.name = os.custom_source_sales_order
		where os.docstatus = 1 and os.output_weight > 0 order by os.creation desc""", as_dict=True)
	alloc = frappe.db.has_column("Outturn Statement", "custom_allocated_customer")
	names = [o.name for o in ots]
	gone = _gone_by_outturn(names)
	held = _held_by_outturn(names)
	notes = _coffee_notes(from_date, to_date)
	drafts = {}
	for n in notes:
		if n.docstatus == 0:
			for o in n.outturns:
				drafts.setdefault(o, n.name)
	ready = []
	for o in ots:
		left = flt(o.output_weight) - gone.get(o.name, 0)
		if left <= 0.5:
			continue
		estate = (o.customer in internal) if o.customer else True
		r = frappe._dict(outturn=o.name, number=o.outturn_number or o.name, booking=o.so,
			customer=o.customer_name or o.customer or "", estate=estate, milled=str(o.creation)[:10],
			clean_kg=flt(o.output_weight), gone_kg=gone.get(o.name, 0), left_kg=left, held_kg=held.get(o.name, 0),
			draft=drafts.get(o.name) or drafts.get(o.outturn_number or ""), charges=o.linked_delivery_note)
		r.allocated = frappe.db.get_value("Outturn Statement", o.name, "custom_allocated_customer") if (alloc and estate) else None
		r.store_kg, r.short_kg = _in_store(o.name)
		if r.store_kg is None:
			r.store_kg, r.short_kg = left, 0
		if r.draft:
			r.action, r.next = "open", _("Finish the draft note")
		elif r.store_kg <= 0.5:
			r.action, r.next = "none", _("Not found in the store: check the stock")
		elif not estate:
			r.action, r.next = "dispatch", _("Dispatch to the grower")
		elif r.held_kg > 0.5:
			r.action, r.next = "sales", _("Load a truck on Estate Sales")
		elif r.allocated:
			r.action, r.next = "dispatch", _("Dispatch to {0}").format(
				frappe.db.get_value("Customer", r.allocated, "customer_name") or r.allocated)
		else:
			r.action, r.next = "dispatch", _("Dispatch to a buyer")
		ready.append(r)

	estate_ots = set()
	for o in ots:
		if (o.customer in internal) if o.customer else True:
			estate_ots.update({o.name, o.outturn_number or o.name})
	for n in notes:
		n.estate = any(o in estate_ots for o in n.outturns)
	tickets = _tickets({n.weighbridge_ticket for n in notes if n.get("weighbridge_ticket")})
	tol = flt(frappe.db.get_single_value("Coffee Settings", "dispatch_tolerance_pct")) or 2
	meta = frappe.get_meta("Delivery Note")
	for n in notes:
		n.to_grower = n.customer not in internal and any(
			(o.customer == n.customer) for o in ots if o.name in n.outturns or o.outturn_number in n.outturns)
		n.missing = missing_truck_details(n, meta) if n.docstatus == 0 else []
		t = tickets.get(n.get("weighbridge_ticket"))
		if t:
			n.ticket_no = t.ticket_no or t.name
			n.truck_net_kg = flt(t.net_kg)
			n.diff_kg = flt(t.net_kg) - n.kg
			n.diff_pct = (n.diff_kg / flt(t.net_kg) * 100) if flt(t.net_kg) else 0
			n.off = abs(n.diff_pct) > tol
	sent = [n for n in notes if n.docstatus == 1]
	from upande_coffee import dispatch_approval as ap

	return {
		"ready": ready, "notes": notes, "tolerance": tol,
		"approval": {"required": ap.enabled(), "mine": _approval_rows(ap.pending_for()) if frappe.db.has_column(
			"Delivery Note", "custom_dispatch_approval") else []},
		"totals": {
			"ready_kg": sum(r.store_kg for r in ready),
			"ready_grower_kg": sum(r.store_kg for r in ready if not r.estate),
			"ready_estate_kg": sum(r.store_kg for r in ready if r.estate),
			"short_kg": sum(r.short_kg for r in ready),
			"draft_count": sum(1 for n in notes if n.docstatus == 0),
			"draft_kg": sum(n.kg for n in notes if n.docstatus == 0),
			"sent_count": len(sent), "sent_kg": sum(n.kg for n in sent),
			"sent_unweighed": sum(1 for n in sent if not n.get("weighbridge_ticket")),
		},
		"split": {k: {
			"ready_kg": sum(r.store_kg for r in ready if r.estate == est),
			"ready_count": sum(1 for r in ready if r.estate == est),
			"short_kg": sum(r.short_kg for r in ready if r.estate == est),
			"draft_count": sum(1 for n in notes if n.docstatus == 0 and n.estate == est),
			"draft_kg": sum(n.kg for n in notes if n.docstatus == 0 and n.estate == est),
			"sent_count": sum(1 for n in sent if n.estate == est),
			"sent_kg": sum(n.kg for n in sent if n.estate == est),
			"sent_unweighed": sum(1 for n in sent if n.estate == est and not n.get("weighbridge_ticket")),
		} for k, est in (("outgrower", False), ("estate", True))},
	}


@frappe.whitelist(methods=["POST"])
def set_truck(name, vehicle_no=None, driver_name=None, custom_dispatch_permit=None, custom_dispatch_destination=None):
	"""Truck details on a draft coffee dispatch note."""
	doc = frappe.get_doc("Delivery Note", name)
	doc.check_permission("write")
	if doc.docstatus != 0:
		frappe.throw(_("{0} is already submitted: its truck details can no longer change.").format(name))
	vals = {"vehicle_no": vehicle_no, "driver_name": driver_name,
		"custom_dispatch_permit": custom_dispatch_permit, "custom_dispatch_destination": custom_dispatch_destination}
	for f, v in vals.items():
		if doc.meta.has_field(f):
			doc.set(f, (v or "").strip())
	doc.save()
	return {"name": doc.name, "missing": missing_truck_details(doc)}


@frappe.whitelist()
def get_truck(name):
	"""A coffee note's truck details, for the truck form."""
	doc = frappe.get_doc("Delivery Note", name)
	doc.check_permission("read")
	out = {f: doc.get(f) or "" for f in TRUCK if doc.meta.has_field(f)}
	out.update(name=doc.name, docstatus=doc.docstatus, customer=doc.customer_name or doc.customer,
		kg=sum(flt(i.stock_qty) for i in doc.items), missing=missing_truck_details(doc),
		ticket=doc.get("weighbridge_ticket") or "")
	# the last destination this customer's coffee went to, to save typing
	if not out.get("custom_dispatch_destination") and frappe.db.has_column("Delivery Note", "custom_dispatch_destination"):
		out["last_destination"] = frappe.db.get_value("Delivery Note", {"customer": doc.customer, "docstatus": 1,
			"custom_dispatch_destination": ["is", "set"]}, "custom_dispatch_destination", order_by="posting_date desc") or ""
	return out


# ── the dispatch note editor (popup) ────────────────────────────────────────
# Two kinds of note, never mixed on one truck:
# - outgrower: outturn grades of any outgrowers (several growers on one truck); the customer
#   is the receiver the truck delivers to; no price (it is the growers' own coffee).
# - estate: estate outturn grades to a buyer; no price on the note (accounts invoice it);
#   saving allocates each outturn to the buyer (one allocated to another buyer is refused).
# A "sale" note is an estate note made on Estate Sales (priced, against the buyer's order,
# from held lots): its rows stay as made there, only its truck details change here.

HEADER = ("customer", "posting_date", "vehicle_no", "driver_name", "custom_dispatch_permit",
	"custom_dispatch_destination", "custom_weighbridge_ticket_no", "instructions")


def _owner_of(outturns):
	"""{outturn: (customer, customer name, booking)} from each outturn's booking."""
	if not outturns:
		return {}
	return {r.name: (r.customer, r.customer_name or r.customer, r.so) for r in frappe.db.sql(
		"""select os.name, os.custom_source_sales_order so, so.customer, so.customer_name
		from `tabOutturn Statement` os left join `tabSales Order` so on so.name = os.custom_source_sales_order
		where os.name in %s""", (tuple(outturns),), as_dict=True)}


def _note_kind(doc):
	"""'outgrower', 'estate' (estate coffee, made in the editor, no price) or 'sale' (estate
	coffee made on Estate Sales: priced or against the buyer's order)."""
	from upande_coffee.ownership import is_outgrower_outturn

	for o in {r.custom_outturn_number for r in doc.items if r.get("custom_outturn_number")}:
		if frappe.db.exists("Outturn Statement", o) and not is_outgrower_outturn(frappe.get_doc("Outturn Statement", o)):
			priced = any(flt(r.rate) > 0 or r.get("against_sales_order") for r in doc.items
				if r.get("custom_outturn_number"))
			return "sale" if priced else "estate"
	return "outgrower"


def _allocated(outturn):
	if not frappe.db.has_column("Outturn Statement", "custom_allocated_customer"):
		return None
	return frappe.db.get_value("Outturn Statement", outturn, "custom_allocated_customer")


@frappe.whitelist()
def editor_options(name=None):
	"""What the editor can put on a note: milled outturns with their grades still in the store
	(a draft being edited does not count against itself), outgrowers' and estate ones (estate:
	true, with the buyer it is allocated to, if any), and the bag weight."""
	frappe.has_permission("Delivery Note", "read", throw=True)
	from upande_coffee.ownership import is_outgrower_outturn

	internal = _internal()
	ots = frappe.db.sql("""select os.name, os.outturn_number, os.creation, so.customer, so.customer_name
		from `tabOutturn Statement` os join `tabSales Order` so on so.name = os.custom_source_sales_order
		where os.docstatus = 1 and os.output_weight > 0 order by so.customer_name, os.name""", as_dict=True)
	out = []
	for o in ots:
		estate = o.customer in internal or not is_outgrower_outturn(frappe.get_doc("Outturn Statement", o.name), internal)
		grades = _grades_in_store(o.name, exclude_doc=name) or []
		if not any(g.remaining_kg > 0.5 for g in grades):
			continue
		row = {"outturn": o.name, "number": o.outturn_number or o.name, "grower": o.customer,
			"grower_name": o.customer_name or o.customer, "milled": str(o.creation)[:10], "estate": estate,
			"grades": [g for g in grades if g.remaining_kg > 0.5]}
		if estate:
			row["allocated"] = _allocated(o.name) or ""
			row["allocated_name"] = (frappe.db.get_value("Customer", row["allocated"], "customer_name")
				if row["allocated"] else "") or row["allocated"]
		out.append(row)
	return {"outturns": out, "bag_kg": flt(frappe.db.get_single_value("Coffee Settings", "bag_weight_kg")) or 60,
		"today": frappe.utils.nowdate()}


@frappe.whitelist()
def search_customers(q=None):
	"""Receivers for the note: any enabled customer, outgrowers and past receivers first."""
	frappe.has_permission("Customer", "read", throw=True)
	like = f"%{(q or '').strip()}%"
	rows = frappe.db.sql("""select c.name, c.customer_name, c.customer_group,
			(select count(*) from `tabDelivery Note` d where d.customer = c.name and d.docstatus = 1) used
		from `tabCustomer` c where c.disabled = 0 and (c.name like %(l)s or c.customer_name like %(l)s)
		order by used desc, c.customer_name limit 20""", {"l": like}, as_dict=True)
	return rows


@frappe.whitelist()
def get_note(name):
	doc = frappe.get_doc("Delivery Note", name)
	doc.check_permission("read")
	owners = _owner_of({r.custom_outturn_number for r in doc.items if r.get("custom_outturn_number")})
	rows = []
	for r in doc.items:
		if not r.get("custom_outturn_number") or not frappe.get_cached_value("Item", r.item_code, "is_stock_item"):
			continue
		ow = owners.get(r.custom_outturn_number, (None, "", None))
		rows.append({"outturn": r.custom_outturn_number, "item_code": r.item_code, "grade": r.item_code.replace("Coffee Grade ", ""),
			"bags": flt(r.get("custom_no_of_bags")), "pockets": flt(r.get("custom_no_of_pockets")), "kg": flt(r.qty),
			"grower": ow[0], "grower_name": ow[1], "outgrower": r.get("custom_outgrower") or ow[1] or ""})
	head = {f: doc.get(f) or "" for f in HEADER if doc.meta.has_field(f)}
	head["posting_date"] = str(doc.posting_date or "")
	return {"name": doc.name, "docstatus": doc.docstatus, "kind": _note_kind(doc), "customer_name": doc.customer_name,
		"header": head, "rows": rows, "ticket": doc.get("weighbridge_ticket") or "",
		"missing": missing_truck_details(doc) if doc.docstatus == 0 else [],
		"approval": _approval(doc)}


# ── approval before the truck leaves (upande_coffee.dispatch_approval) ────────
def _approval(doc):
	if not doc.meta.has_field("custom_dispatch_approval"):
		return None
	from upande_coffee.dispatch_approval import state_info

	return state_info(doc)


def _approval_rows(names):
	out = []
	for name in names:
		d = frappe.get_doc("Delivery Note", name)
		from upande_coffee.dispatch_approval import requester, state_info

		info = state_info(d)
		out.append({"name": d.name, "customer": d.customer_name or d.customer, "kg": sum(flt(r.qty) for r in d.items),
			"vehicle_no": d.get("vehicle_no") or "", "driver_name": d.get("driver_name") or "",
			"asked_by": frappe.db.get_value("User", requester(d), "full_name") or requester(d),
			"waiting_on": info["waiting_on"], "state": info["state"]})
	return out


def _approver_doc(name):
	"""Approvers act on the note without needing access to Delivery Notes: holding the step's role
	is the right (dispatch_approval checks it), and they see the note in the email's PDF."""
	return frappe.get_doc("Delivery Note", name)


@frappe.whitelist(methods=["POST"])
def request_approval(name):
	from upande_coffee import dispatch_approval as ap

	doc = frappe.get_doc("Delivery Note", name)
	doc.check_permission("write")
	return ap.request(doc)


@frappe.whitelist(methods=["POST"])
def approve_note(name, note=None):
	from upande_coffee import dispatch_approval as ap

	return ap.approve(_approver_doc(name), note)


@frappe.whitelist(methods=["POST"])
def send_back_note(name, reason=None):
	from upande_coffee import dispatch_approval as ap

	return ap.send_back(_approver_doc(name), reason)


@frappe.whitelist()
def approval_info(name):
	"""The note's approval for the desk form (None for a note that isn't coffee dispatch)."""
	from upande_coffee.dispatch import is_coffee_dispatch

	doc = frappe.get_doc("Delivery Note", name)
	if not is_coffee_dispatch(doc):
		return None
	return _approval(doc)


@frappe.whitelist()
def approval_pdf(name):
	"""The note as a PDF for an approver, who may not otherwise read Delivery Notes (it is in their email too)."""
	from upande_coffee import dispatch_approval as ap
	from upande_coffee.dispatch import DISPATCH_PRINT_FORMAT, is_coffee_dispatch

	doc = frappe.get_doc("Delivery Note", name)
	may = frappe.has_permission("Delivery Note", "read", doc=doc) or (
		is_coffee_dispatch(doc) and doc.get("custom_dispatch_approval")
		and set(frappe.get_roles()) & {r for _s, r, _l in ap.steps()})
	if not may:
		raise frappe.PermissionError
	f = frappe.attach_print(doc.doctype, doc.name, print_format=DISPATCH_PRINT_FORMAT, file_name=doc.name)
	frappe.local.response.filename = f["fname"]
	frappe.local.response.filecontent = f["fcontent"]
	frappe.local.response.type = "pdf"


@frappe.whitelist()
def my_approvals():
	from upande_coffee import dispatch_approval as ap

	return _approval_rows(ap.pending_for())


def _currency_for(doc):
	"""The receiver's own currency (a USD party's ledger takes no KES note, even at rate 0)."""
	from erpnext.accounts.party import get_party_account_currency
	from erpnext.setup.utils import get_exchange_rate

	cur = get_party_account_currency("Customer", doc.customer, doc.company) or \
		frappe.db.get_value("Customer", doc.customer, "default_currency") or \
		frappe.get_cached_value("Company", doc.company, "default_currency")
	company_cur = frappe.get_cached_value("Company", doc.company, "default_currency")
	doc.currency = cur
	doc.conversion_rate = 1 if cur == company_cur else (get_exchange_rate(cur, company_cur, doc.posting_date) or 1)


def _set_posting(doc, chosen):
	"""A note dated today is posted when it is saved and again when it is submitted (the truck
	leaves), so coffee milled after the draft was made counts. A past date is fixed at the end
	of that day; a future one is left for ERPNext to refuse."""
	from frappe.utils import getdate, nowdate

	today = getdate(nowdate())
	day = getdate(chosen) if chosen else today
	doc.posting_date = day
	doc.set_posting_time = 0 if day == today else 1
	if day < today:
		doc.posting_time = "23:59:59"


@frappe.whitelist(methods=["POST"])
def save_note(data, submit=0):
	"""Create or update a coffee dispatch note from the editor, then submit it if asked.

	data: {name?, header: {customer, posting_date, vehicle_no, ...}, rows: [{outturn, item_code, bags, pockets, outgrower}]}.
	data.kind ('outgrower' or 'estate') says what a new note carries. Outgrower and estate notes
	take their rows from the editor; a sale note made on Estate Sales keeps its rows (from the
	buyer's order and held lots) and only its header changes."""
	import json

	from upande_coffee.api.journeyapi import _stamp
	from upande_coffee.ownership import is_outgrower_outturn

	data = frappe._dict(json.loads(data) if isinstance(data, str) else data)
	head = frappe._dict(data.get("header") or {})
	if data.get("name"):
		doc = frappe.get_doc("Delivery Note", data.name)
		doc.check_permission("write")
		if doc.docstatus != 0:
			frappe.throw(_("{0} is already submitted: it can no longer change.").format(doc.name))
		kind = _note_kind(doc)
	else:
		frappe.has_permission("Delivery Note", "create", throw=True)
		doc, kind = frappe.new_doc("Delivery Note"), ("estate" if data.get("kind") == "estate" else "outgrower")

	for f in HEADER:
		if f in head and doc.meta.has_field(f) and not (kind == "sale" and f == "customer"):
			v = head.get(f)
			doc.set(f, v.strip() if isinstance(v, str) else v)
	_set_posting(doc, head.get("posting_date") or doc.posting_date)

	if kind in ("outgrower", "estate"):
		est = kind == "estate"
		if est and not (doc.customer or "").strip():
			frappe.throw(_("Choose the buyer the estate coffee goes to."))
		if est and doc.customer in _internal():
			frappe.throw(_("{0} is the estate itself: choose the buyer the coffee goes to.").format(doc.customer))
		rows = [frappe._dict(r) for r in (data.get("rows") or []) if r.get("outturn") and r.get("item_code")]
		if not rows:
			frappe.throw(_("Add at least one outturn grade to the note."))
		bag_kg = flt(frappe.db.get_single_value("Coffee Settings", "bag_weight_kg")) or 60
		internal = _internal()
		seen, grades = set(), {}
		for r in rows:
			key = (r.outturn, r.item_code)
			if key in seen:
				frappe.throw(_("Outturn {0}, {1} is on the note twice: put it on one row.").format(r.outturn, r.item_code))
			seen.add(key)
			if r.outturn not in grades:
				ot = frappe.get_doc("Outturn Statement", r.outturn)
				if ot.docstatus != 1:
					frappe.throw(_("Outturn {0} is not milled (submitted) yet.").format(r.outturn))
				is_og = is_outgrower_outturn(ot, internal)
				if est and is_og:
					frappe.throw(_("Outturn {0} is an outgrower's coffee: put it on an outgrower note.").format(r.outturn))
				if not est and not is_og:
					frappe.throw(_("Outturn {0} is estate coffee: put it on an estate note.").format(r.outturn))
				if est:
					taken = _allocated(r.outturn)
					if taken and taken != doc.customer:
						frappe.throw(_("Outturn {0} is allocated to {1}: it cannot go to {2}.").format(
							r.outturn, taken, doc.customer))
				grades[r.outturn] = {g.item_code: g for g in (_grades_in_store(r.outturn, exclude_doc=doc.name if not doc.is_new() else None) or [])}
			g = grades[r.outturn].get(r.item_code)
			if not g:
				frappe.throw(_("Outturn {0} has no grade {1}.").format(r.outturn, r.item_code))
			r.kg = flt(cint(r.get("bags")) * bag_kg + flt(r.get("pockets")), 2)
			if r.kg <= 0:
				frappe.throw(_("Outturn {0}, {1}: put in bags or pockets.").format(r.outturn, g.grade))
			if r.kg > g.store_kg + 0.01:
				frappe.throw(_("Outturn {0}, {1}: {2} kg on the note but the store holds {3} kg of it.").format(
					r.outturn, g.grade, r.kg, flt(g.store_kg, 2)))
			r.g = g
		owners = _owner_of({r.outturn for r in rows})
		if not doc.customer:
			doc.customer = owners[rows[0].outturn][0]
		doc.set("items", [])
		has_og = frappe.get_meta("Delivery Note Item").has_field("custom_outgrower")
		for r in rows:
			ow = owners.get(r.outturn, (None, "", None))
			if has_og:
				r.custom_outgrower = (r.get("outgrower") or "").strip() or ow[1] or ""
			doc.append("items", {
				"item_code": r.item_code, "qty": r.kg, "uom": "Kilogram", "rate": 0, "price_list_rate": 0,
				"custom_outturn_number": r.outturn, "custom_no_of_bags": cint(r.bags), "custom_no_of_pockets": flt(r.pockets),
				"batch_no": r.g.batch, "use_serial_batch_fields": 1 if r.g.batch else 0, "warehouse": r.g.warehouse,
				"allow_zero_valuation_rate": 1, **({"custom_outgrower": r.custom_outgrower} if has_og else {}),
				"description": f"{r.g.grade} - estate outturn {r.outturn}" if est else f"{r.g.grade} - outturn {r.outturn} ({ow[1]})",
			})
		# the mill's company (the coffee's store), never the user's default company
		doc.company = frappe.db.get_value("Warehouse", rows[0].g.warehouse, "company") or \
			frappe.db.get_value("Sales Order", owners[rows[0].outturn][2], "company") or doc.company
		_currency_for(doc)
		if not doc.get("instructions"):
			if est:
				doc.instructions = "Estate clean coffee, outturns " + ", ".join(sorted({r.outturn for r in rows})) + "."
			else:
				growers = sorted({owners[r.outturn][1] for r in rows})
				doc.instructions = "Outgrowers' clean coffee: " + ", ".join(growers) + "."
		_stamp(doc, owners[rows[0].outturn][2])
	if not doc.customer:
		frappe.throw(_("Choose who the truck delivers to."))
	doc.save()
	if kind == "estate" and frappe.db.has_column("Outturn Statement", "custom_allocated_customer"):
		# the buyer now has this coffee: Estate Sales shows it allocated, no other note takes it
		for o in {r.custom_outturn_number for r in doc.items if r.get("custom_outturn_number")}:
			if not _allocated(o):
				frappe.db.set_value("Outturn Statement", o, "custom_allocated_customer", doc.customer, update_modified=False)
	if cint(submit):
		doc.check_permission("submit")
		doc.submit()
	return {"name": doc.name, "docstatus": doc.docstatus, "missing": missing_truck_details(doc) if doc.docstatus == 0 else []}


@frappe.whitelist(methods=["POST"])
def delete_note(name):
	"""Delete a draft coffee dispatch note (a submitted one has moved stock: cancel it on the desk instead)."""
	doc = frappe.get_doc("Delivery Note", name)
	if not any(r.get("custom_outturn_number") for r in doc.items):
		frappe.throw(_("{0} is not a coffee dispatch note.").format(name))
	if doc.docstatus != 0:
		frappe.throw(_("{0} is submitted: the coffee has left the store. Cancel it on the desk instead of deleting it.").format(name))
	doc.check_permission("delete")
	# an outturn may point at this note; let go of it so the note can be deleted
	for ot in frappe.get_all("Outturn Statement", filters={"linked_delivery_note": name}, pluck="name"):
		frappe.db.set_value("Outturn Statement", ot, "linked_delivery_note", None, update_modified=False)
	frappe.delete_doc("Delivery Note", name)
	return {"name": name, "deleted": 1}
