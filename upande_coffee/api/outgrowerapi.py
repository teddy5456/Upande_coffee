"""Coffee dashboard: booking calendar, outgrowers, receivables and payables.

A booking is a coffee Sales Order (one with an outturn number). Its life:
Draft -> Booked (submitted) -> At Mill (a Coffee Intake received it) ->
Milled (an Outturn Statement milled it) -> Invoiced (a Sales Invoice bills it).

An outgrower is a Customer in the "Outgrower" customer group, or any
non-internal customer that has booked coffee for milling.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, nowdate

OUTGROWER_GROUP = "Outgrower"
TONNE_UOMS = {"tonne", "tonnes", "ton", "tons", "mt", "metric ton"}


def _kg(qty, uom):
	"""Charge lines bill milling by the tonne; everything else is in kg."""
	return flt(qty) * (1000 if (uom or "").strip().lower() in TONNE_UOMS else 1)


def _bu_field(doctype):
	for col in ("business_unit", "custom_business_unit"):
		if frappe.db.has_column(doctype, col):
			return col
	return None


# ─────────────────────────────────────────────────────────────────────────
# Booking progress, shared by the calendar and the outgrower pages
# ─────────────────────────────────────────────────────────────────────────

def _progress(so_names):
	"""{so: {received_kg, milled_kg, clean_kg, invoiced_amount, invoices, intakes, outturns}}"""
	out = {n: frappe._dict(received_kg=0, milled_kg=0, clean_kg=0, invoiced_amount=0, outstanding=0,
		intakes=[], outturns=[], invoices=[]) for n in so_names}
	if not so_names:
		return out
	for r in frappe.db.sql(
		"""SELECT c.name, c.sales_order, c.posting_date, COALESCE(SUM(i.qty_kg), 0) AS kg
		FROM `tabCoffee Intake` c LEFT JOIN `tabCoffee Intake Item` i ON i.parent = c.name
		WHERE c.docstatus = 1 AND c.sales_order IN %(s)s GROUP BY c.name""", {"s": tuple(so_names)}, as_dict=True):
		p = out[r.sales_order]
		p.received_kg += flt(r.kg)
		p.intakes.append({"name": r.name, "date": r.posting_date, "kg": flt(r.kg)})
	for r in frappe.get_all("Outturn Statement",
			filters={"custom_source_sales_order": ["in", so_names], "docstatus": 1},
			fields=["name", "custom_source_sales_order", "parchment_weight", "output_weight", "modified"]):
		p = out[r.custom_source_sales_order]
		p.milled_kg += flt(r.parchment_weight)
		p.clean_kg += flt(r.output_weight)
		p.outturns.append({"name": r.name, "date": str(r.modified)[:10], "parchment_kg": flt(r.parchment_weight),
			"clean_kg": flt(r.output_weight)})
	for r in frappe.db.sql(
		"""SELECT DISTINCT si.name, sii.sales_order, si.posting_date, si.grand_total, si.outstanding_amount, si.currency
		FROM `tabSales Invoice Item` sii JOIN `tabSales Invoice` si ON si.name = sii.parent
		WHERE si.docstatus = 1 AND sii.sales_order IN %(s)s""", {"s": tuple(so_names)}, as_dict=True):
		p = out[r.sales_order]
		if any(i["name"] == r.name for i in p.invoices):
			continue
		p.invoiced_amount += flt(r.grand_total)
		p.outstanding += flt(r.outstanding_amount)
		p.invoices.append({"name": r.name, "date": r.posting_date, "amount": flt(r.grand_total),
			"outstanding": flt(r.outstanding_amount), "currency": r.currency})
	return out


def _dispatched_by_outturn(outturns):
	"""Clean kg that left on Delivery Notes, per outturn number (batches {outturn}-{grade})."""
	from upande_coffee.api.dashboardapi import _grade_items

	grades = tuple(_grade_items().keys())
	res = {}
	if not (grades and outturns):
		return res
	for o in outturns:
		if not o:
			continue
		res[o] = flt(frappe.db.sql(
			"""SELECT -SUM(sbe.qty) FROM `tabStock Ledger Entry` sle
			JOIN `tabSerial and Batch Entry` sbe ON sbe.parent = sle.serial_and_batch_bundle
			WHERE sle.item_code IN %(g)s AND sle.voucher_type = 'Delivery Note' AND sle.is_cancelled = 0
			  AND sbe.batch_no LIKE %(b)s""", {"g": grades, "b": o + "-%"})[0][0])
	return res


def _status(so, p):
	if so.docstatus == 0:
		return "Draft"
	if p.invoices:
		return "Invoiced"
	if p.outturns:
		return "Milled"
	if p.intakes:
		return "At Mill"
	return "Booked"


def _types(so_names):
	out = {}
	if not so_names:
		return out
	for r in frappe.get_all("Endebess Parchment Type",
			filters={"parent": ["in", so_names], "parenttype": "Sales Order"},
			fields=["parent", "parchment_type", "expected_bags", "expected_weight_kg", "source_warehouse"],
			order_by="parent asc, idx asc"):
		out.setdefault(r.parent, []).append({
			"type": (r.parchment_type or "").replace("Coffee Parchment-", ""),
			"bags": cint(r.expected_bags), "kg": flt(r.expected_weight_kg), "source": r.source_warehouse})
	return out


def _internal_customers():
	return set(frappe.get_all("Customer", filters={"is_internal_customer": 1}, pluck="name"))


# ─────────────────────────────────────────────────────────────────────────
# Calendar
# ─────────────────────────────────────────────────────────────────────────

@frappe.whitelist()
def get_calendar(start=None, end=None, grower=None):
	"""Bookings whose delivery date falls in [start, end], with how far each has got."""
	start = getdate(start or nowdate())
	end = getdate(end or add_days(start, 41))
	filters = {"docstatus": ["<", 2], "custom_outturn_number": ["is", "set"],
		"delivery_date": ["between", [start, end]]}
	if grower:
		filters["customer"] = grower
	sos = frappe.get_all("Sales Order", filters=filters,
		fields=["name", "docstatus", "customer", "customer_name", "transaction_date", "delivery_date",
			"custom_outturn_number", "custom_expected_bags", "custom_expected_parchment_weight_kg"],
		order_by="delivery_date asc, creation asc", limit_page_length=0)
	names = [s.name for s in sos]
	prog, types, internal = _progress(names), _types(names), _internal_customers()
	rows = []
	for s in sos:
		p = prog[s.name]
		rows.append({
			"name": s.name, "outturn": s.custom_outturn_number, "date": s.delivery_date or s.transaction_date,
			"customer": s.customer, "customer_name": s.customer_name or s.customer,
			"estate": s.customer in internal, "kg": flt(s.custom_expected_parchment_weight_kg),
			"bags": cint(s.custom_expected_bags), "types": [t["type"] for t in types.get(s.name, [])],
			"status": _status(s, p), "received_kg": p.received_kg, "clean_kg": p.clean_kg,
		})
	return {"start": str(start), "end": str(end), "bookings": rows, "today": nowdate()}


@frappe.whitelist()
def get_booking(name):
	"""Everything about one booking, for the calendar's side panel."""
	so = frappe.get_doc("Sales Order", name)
	so.check_permission("read")
	p = _progress([name])[name]
	disp = _dispatched_by_outturn([so.custom_outturn_number]).get(so.custom_outturn_number, 0)
	return {
		"name": so.name, "docstatus": so.docstatus, "outturn": so.custom_outturn_number,
		"customer": so.customer, "customer_name": so.customer_name,
		"estate": bool(frappe.db.get_value("Customer", so.customer, "is_internal_customer")),
		"booking_date": so.transaction_date, "delivery_date": so.delivery_date,
		"harvest_date": so.get("custom_harvest_date"), "transport": cint(so.get("custom_transport_expenses")),
		"bags": cint(so.custom_expected_bags), "kg": flt(so.custom_expected_parchment_weight_kg),
		"types": _types([name]).get(name, []),
		"charges": [{"item": i.item_code, "qty": flt(i.qty), "uom": i.uom, "amount": flt(i.amount)} for i in so.items],
		"currency": so.currency, "grand_total": flt(so.grand_total),
		"status": _status(so, p),
		"received_kg": p.received_kg, "milled_kg": p.milled_kg, "clean_kg": p.clean_kg, "dispatched_kg": disp,
		"invoiced_amount": p.invoiced_amount, "outstanding": p.outstanding,
		"intakes": p.intakes, "outturns": p.outturns, "invoices": p.invoices,
	}


@frappe.whitelist(methods=["POST"])
def move_booking(name, date):
	"""Change a booking's delivery date (drag on the calendar). Drafts only:
	a submitted order keeps its date unless changed on the desk form."""
	so = frappe.get_doc("Sales Order", name)
	if so.docstatus != 0:
		frappe.throw(_("Only a draft booking can be moved. {0} is already submitted.").format(name))
	so.check_permission("write")
	# only the dates change: set them directly rather than re-validating the
	# whole order (its charges are rebuilt when it is next saved or submitted)
	new = getdate(date)
	upd = {"delivery_date": new}
	if getdate(so.transaction_date) > new:
		upd["transaction_date"] = new
	so.db_set(upd, notify=True)
	for i in so.items:
		i.db_set("delivery_date", new)
	so.add_comment("Info", _("Due date moved to {0} on the coffee booking calendar.").format(frappe.format(new, "Date")))
	return {"name": so.name, "delivery_date": str(new)}


# ─────────────────────────────────────────────────────────────────────────
# Outgrowers
# ─────────────────────────────────────────────────────────────────────────

def _outgrower_names():
	booked = set(frappe.db.sql_list(
		"""SELECT DISTINCT so.customer FROM `tabSales Order` so JOIN `tabCustomer` c ON c.name = so.customer
		WHERE so.docstatus < 2 AND IFNULL(so.custom_outturn_number, '') != '' AND c.is_internal_customer = 0"""))
	grouped = set(frappe.get_all("Customer", filters={"customer_group": OUTGROWER_GROUP}, pluck="name")) \
		if frappe.db.exists("Customer Group", OUTGROWER_GROUP) else set()
	return booked | grouped


def _summaries(customers):
	"""Per outgrower: bookings, booked/received/milled/clean/dispatched kg, invoiced, outstanding."""
	if not customers:
		return {}
	sos = frappe.get_all("Sales Order",
		filters={"customer": ["in", list(customers)], "docstatus": ["<", 2], "custom_outturn_number": ["is", "set"]},
		fields=["name", "customer", "docstatus", "custom_outturn_number", "custom_expected_parchment_weight_kg",
			"delivery_date", "transaction_date"], limit_page_length=0)
	prog = _progress([s.name for s in sos])
	disp = _dispatched_by_outturn([s.custom_outturn_number for s in sos if s.docstatus == 1])
	out = {c: frappe._dict(bookings=0, open_bookings=0, booked_kg=0, received_kg=0, milled_kg=0, clean_kg=0,
		dispatched_kg=0, invoiced=0, last_booking=None) for c in customers}
	for s in sos:
		o, p = out[s.customer], prog[s.name]
		o.bookings += 1
		o.booked_kg += flt(s.custom_expected_parchment_weight_kg)
		o.received_kg += p.received_kg
		o.milled_kg += p.milled_kg
		o.clean_kg += p.clean_kg
		o.dispatched_kg += disp.get(s.custom_outturn_number, 0)
		o.invoiced += p.invoiced_amount
		if _status(s, p) not in ("Invoiced",):
			o.open_bookings += 1
		d = str(s.delivery_date or s.transaction_date)
		o.last_booking = max(o.last_booking or d, d)
	# outstanding on every submitted invoice to the outgrower, not just booking-linked ones
	for c, amt in frappe.db.sql(
		"""SELECT customer, SUM(outstanding_amount) FROM `tabSales Invoice`
		WHERE docstatus = 1 AND customer IN %(c)s GROUP BY customer""", {"c": tuple(customers)}):
		out[c].outstanding = flt(amt)
	for o in out.values():
		o.setdefault("outstanding", 0)
		o.at_mill_kg = max(0, o.received_kg - o.milled_kg)
		o.in_store_kg = max(0, o.clean_kg - o.dispatched_kg)
	return out


@frappe.whitelist()
def list_outgrowers():
	names = _outgrower_names()
	if not names:
		return {"outgrowers": [], "totals": {}}
	custs = frappe.get_all("Customer", filters={"name": ["in", list(names)]},
		fields=["name", "customer_name", "customer_group", "mobile_no", "email_id", "disabled",
			"default_currency"] + [f for f in ("custom_grower_code", "custom_outgrower_location", "custom_outgrower_farm")
			if frappe.db.has_column("Customer", f)], order_by="customer_name asc", limit_page_length=0)
	summ = _summaries(names)
	rows = []
	for c in custs:
		rows.append(dict(c, **summ.get(c.name, {})))
	keys = ("bookings", "booked_kg", "received_kg", "at_mill_kg", "clean_kg", "in_store_kg", "dispatched_kg")
	totals = {k: sum(flt(r.get(k)) for r in rows) for k in keys}
	return {"outgrowers": rows, "totals": totals, "group_exists": bool(frappe.db.exists("Customer Group", OUTGROWER_GROUP))}


@frappe.whitelist()
def get_outgrower(name):
	c = frappe.get_doc("Customer", name)
	c.check_permission("read")
	sos = frappe.get_all("Sales Order",
		filters={"customer": name, "docstatus": ["<", 2], "custom_outturn_number": ["is", "set"]},
		fields=["name", "docstatus", "custom_outturn_number", "delivery_date", "transaction_date",
			"custom_expected_bags", "custom_expected_parchment_weight_kg", "grand_total", "currency"],
		order_by="delivery_date desc, creation desc", limit_page_length=0)
	names = [s.name for s in sos]
	prog, types = _progress(names), _types(names)
	disp = _dispatched_by_outturn([s.custom_outturn_number for s in sos if s.docstatus == 1])
	bookings, intakes, outturns = [], [], []
	for s in sos:
		p = prog[s.name]
		bookings.append({
			"name": s.name, "outturn": s.custom_outturn_number, "date": s.delivery_date or s.transaction_date,
			"types": [t["type"] for t in types.get(s.name, [])], "bags": cint(s.custom_expected_bags),
			"kg": flt(s.custom_expected_parchment_weight_kg), "received_kg": p.received_kg, "milled_kg": p.milled_kg,
			"clean_kg": p.clean_kg, "dispatched_kg": disp.get(s.custom_outturn_number, 0),
			"status": _status(s, p), "amount": flt(s.grand_total), "currency": s.currency})
		intakes += [dict(i, outturn=s.custom_outturn_number) for i in p.intakes]
		outturns += [dict(o, outturn=s.custom_outturn_number) for o in p.outturns]
	invoices = frappe.get_all("Sales Invoice", filters={"customer": name, "docstatus": 1},
		fields=["name", "posting_date", "grand_total", "outstanding_amount", "currency", "status"],
		order_by="posting_date desc", limit_page_length=50)
	return {
		"name": c.name, "customer_name": c.customer_name, "customer_group": c.customer_group,
		"grower_code": c.get("custom_grower_code"), "mobile_no": c.mobile_no, "email_id": c.email_id,
		"location": c.get("custom_outgrower_location"), "farm": c.get("custom_outgrower_farm"),
		"currency": c.default_currency, "disabled": c.disabled,
		"summary": _summaries({name}).get(name, {}),
		"bookings": bookings, "intakes": intakes, "outturns": outturns, "invoices": invoices,
	}


def _ensure_group():
	if not frappe.db.exists("Customer Group", OUTGROWER_GROUP):
		frappe.get_doc({"doctype": "Customer Group", "customer_group_name": OUTGROWER_GROUP,
			"parent_customer_group": "All Customer Groups", "is_group": 0}).insert(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def save_outgrower(name=None, customer_name=None, grower_code=None, mobile_no=None, email_id=None,
		location=None, farm=None, currency=None):
	"""Add a new outgrower or update one. New ones go in the Outgrower group;
	phone and e-mail live on the customer's primary contact."""
	if not (customer_name or "").strip():
		frappe.throw(_("Name is required."))
	_ensure_group()
	if name:
		c = frappe.get_doc("Customer", name)
	else:
		c = frappe.new_doc("Customer")
		c.customer_type = "Company"
		c.customer_group = OUTGROWER_GROUP
		c.territory = frappe.db.get_value("Territory", {"is_group": 0}, "name") or "All Territories"
		# some sites make the price list mandatory on Customer: the milling-charges list fits an outgrower
		c.default_price_list = (frappe.get_cached_doc("Coffee Settings").get("endebess_price_list")
			or frappe.db.get_single_value("Selling Settings", "selling_price_list"))
		if mobile_no:
			c.mobile_no = mobile_no
		if email_id:
			c.email_id = email_id
	c.customer_name = customer_name.strip()
	if c.meta.has_field("custom_grower_code"):
		c.custom_grower_code = grower_code
	if c.meta.has_field("custom_outgrower_location"):
		c.custom_outgrower_location = location
	if c.meta.has_field("custom_outgrower_farm"):
		c.custom_outgrower_farm = farm
	if currency:
		c.default_currency = currency
	c.save() if name else c.insert()
	if name:
		_update_contact(c, mobile_no, email_id)
	return {"name": c.name}


def _update_contact(c, mobile_no, email_id):
	if not (mobile_no or email_id):
		return
	contact = c.customer_primary_contact
	if contact:
		ct = frappe.get_doc("Contact", contact)
	else:
		ct = frappe.new_doc("Contact")
		ct.first_name = c.customer_name
		ct.append("links", {"link_doctype": "Customer", "link_name": c.name})
	if mobile_no and mobile_no not in [p.phone for p in ct.phone_nos]:
		for p in ct.phone_nos:
			p.is_primary_mobile_no = 0
		ct.append("phone_nos", {"phone": mobile_no, "is_primary_mobile_no": 1})
	if email_id and email_id not in [e.email_id for e in ct.email_ids]:
		for e in ct.email_ids:
			e.is_primary = 0
		ct.append("email_ids", {"email_id": email_id, "is_primary": 1})
	ct.save()
	if not c.customer_primary_contact:
		frappe.db.set_value("Customer", c.name, "customer_primary_contact", ct.name)
	frappe.db.set_value("Customer", c.name, {"mobile_no": ct.mobile_no, "email_id": ct.email_id})


@frappe.whitelist(methods=["POST"])
def mark_outgrower(name):
	"""Put an existing customer in the Outgrower group."""
	_ensure_group()
	frappe.db.set_value("Customer", name, "customer_group", OUTGROWER_GROUP)
	return {"name": name}


# ─────────────────────────────────────────────────────────────────────────
# Receivables and payables
# ─────────────────────────────────────────────────────────────────────────

def _charge_kind(item_code, settings):
	if item_code == settings.get("endebess_milling_item"):
		return "Milling"
	if item_code == settings.get("endebess_handling_item"):
		return "Handling"
	if item_code == settings.get("endebess_transport_item"):
		return "Transport"
	if (item_code or "").startswith("Coffee Grade"):
		return "Coffee sales"
	return "Other"


@frappe.whitelist()
def get_finance():
	"""What is owed to Endebess coffee and what it owes, right now."""
	settings = frappe.get_cached_doc("Coffee Settings")
	internal = _internal_customers()
	outgrowers = _outgrower_names()

	# receivables: unpaid coffee invoices (Endebess business unit, or to an outgrower)
	si_bu = _bu_field("Sales Invoice")
	cond = "si.`{0}` LIKE '%%endebess%%'".format(si_bu) if si_bu else "1=0"
	cust_cond = "si.customer IN %(o)s" if outgrowers else "1=0"
	invs = frappe.db.sql(
		"""SELECT si.name, si.customer, si.customer_name, si.posting_date, si.due_date, si.currency,
			si.grand_total, si.outstanding_amount, si.base_grand_total, si.conversion_rate
		FROM `tabSales Invoice` si
		WHERE si.docstatus = 1 AND si.outstanding_amount > 0 AND ({0} OR {1})
		ORDER BY si.posting_date""".format(cond, cust_cond), {"o": tuple(outgrowers) or ("",)}, as_dict=True)
	kinds = {}
	if invs:
		for r in frappe.get_all("Sales Invoice Item", filters={"parent": ["in", [i.name for i in invs]]},
				fields=["parent", "item_code", "amount"]):
			k = kinds.setdefault(r.parent, {})
			kind = _charge_kind(r.item_code, settings)
			k[kind] = k.get(kind, 0) + flt(r.amount)
	today = getdate(nowdate())
	receivables, by_kind = [], {}
	for i in invs:
		total = flt(i.grand_total) or 1
		share = flt(i.outstanding_amount) / total
		split = {k: v * share for k, v in kinds.get(i.name, {}).items()}
		for k, v in split.items():
			by_kind.setdefault(k, {}).setdefault(i.currency, 0)
			by_kind[k][i.currency] += v
		receivables.append({
			"invoice": i.name, "customer": i.customer_name or i.customer, "estate": i.customer in internal,
			"date": i.posting_date, "due_date": i.due_date, "currency": i.currency,
			"outstanding": flt(i.outstanding_amount), "outstanding_kes": flt(i.outstanding_amount) * flt(i.conversion_rate or 1),
			"overdue_days": (today - getdate(i.due_date)).days if i.due_date and getdate(i.due_date) < today else 0,
			"kinds": sorted(split.keys()),
		})

	# payables: harvesters not yet paid + unpaid Endebess purchase invoices
	unpaid_pay = frappe.get_all("Coffee Payment", filters={"docstatus": 1, "paid": 0},
		fields=["name", "date", "harvester_id", "total_buckets", "total_payment"], order_by="date asc", limit_page_length=0)
	drafts = frappe.get_all("Coffee Payment", filters={"docstatus": 0},
		fields=[{"SUM": "total_payment", "as": "amt"}, {"COUNT": "name", "as": "cnt"}])[0]
	pi_bu = _bu_field("Purchase Invoice")
	pis = []
	if pi_bu:
		pis = frappe.db.sql(
			"""SELECT pi.name, pi.supplier, pi.supplier_name, pi.posting_date, pi.due_date, pi.currency,
				pi.outstanding_amount, pi.conversion_rate, pi.remarks
			FROM `tabPurchase Invoice` pi
			WHERE pi.docstatus = 1 AND pi.outstanding_amount > 0 AND pi.`{0}` LIKE '%%endebess%%'
			ORDER BY pi.posting_date""".format(pi_bu), as_dict=True)
	pi_kind = {}
	if pis:
		for r in frappe.get_all("Purchase Invoice Item", filters={"parent": ["in", [p.name for p in pis]]},
				fields=["parent", "item_group", "item_name", "expense_account"], order_by="idx asc"):
			pi_kind.setdefault(r.parent, r.item_group or r.item_name)
	by_supplier = {}
	for p in pis:
		s = by_supplier.setdefault(p.supplier, {"supplier": p.supplier_name or p.supplier, "invoices": 0,
			"outstanding_kes": 0, "oldest": p.posting_date, "kind": pi_kind.get(p.name) or "—"})
		s["invoices"] += 1
		s["outstanding_kes"] += flt(p.outstanding_amount) * flt(p.conversion_rate or 1)
	payables = [{"party": "Harvesters", "kind": "Harvester pay", "count": len(unpaid_pay),
		"amount_kes": sum(flt(r.total_payment) for r in unpaid_pay),
		"oldest": unpaid_pay[0].date if unpaid_pay else None}]
	payables += [{"party": s["supplier"], "kind": s["kind"], "count": s["invoices"], "amount_kes": s["outstanding_kes"],
		"oldest": s["oldest"]} for s in sorted(by_supplier.values(), key=lambda x: -x["outstanding_kes"])]

	return {
		"receivables": receivables,
		"receivable_by_kind": by_kind,
		"receivable_kes": sum(r["outstanding_kes"] for r in receivables),
		"payables": payables,
		"payable_kes": sum(p["amount_kes"] for p in payables),
		"harvester_unpaid": [dict(r) for r in unpaid_pay[:200]],
		"harvester_drafts": {"count": cint(drafts.cnt), "amount": flt(drafts.amt)},
	}
