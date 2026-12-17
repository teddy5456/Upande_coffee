"""Coffee dashboard: booking calendar, outgrowers, receivables and payables.

A booking is a coffee Sales Order (one with an outturn number). Its life:
Draft -> Booked (submitted) -> At Mill (a Coffee Intake received it) ->
Milled (an Outturn Statement milled it) -> Invoiced (a Sales Invoice bills it).

An outgrower is a Customer in the "Outgrower" customer group, or any
non-internal customer that has booked coffee for milling.
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, getdate, nowdate, nowtime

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
		dispatched_kg=0, invoiced=0, at_mill_kg=0, last_booking=None) for c in customers}
	for s in sos:
		o, p = out[s.customer], prog[s.name]
		o.bookings += 1
		o.booked_kg += flt(s.custom_expected_parchment_weight_kg)
		o.received_kg += p.received_kg
		o.milled_kg += p.milled_kg
		# per booking: one booking milled past its loads must not hide another's coffee at the mill
		o.at_mill_kg += max(0, p.received_kg - p.milled_kg)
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
def list_received():
	"""Outgrower parchment received at the mill: one entry per grower, each with its deliveries.

	A delivery is a submitted Coffee Intake on an outgrower's booking. Milling is recorded per
	booking (Outturn Statement), so a delivery carries its booking's milled / clean figures;
	a booking's figures are counted once in the grower and grand totals."""
	names = _outgrower_names()
	if not names:
		return {"growers": [], "totals": {}}
	sos = frappe.get_all("Sales Order",
		filters={"customer": ["in", list(names)], "docstatus": ["<", 2], "custom_outturn_number": ["is", "set"]},
		fields=["name", "customer", "customer_name", "custom_outturn_number"], limit_page_length=0)
	so_map = {s.name: s for s in sos}
	if not so_map:
		return {"growers": [], "totals": {}}
	intakes = frappe.db.sql(
		"""SELECT c.name, c.sales_order, c.posting_date, c.weighbridge_ticket,
			COALESCE(SUM(i.qty_kg), 0) AS kg, COALESCE(SUM(i.bags), 0) AS bags,
			GROUP_CONCAT(DISTINCT i.parchment_type ORDER BY i.parchment_type SEPARATOR '\n') AS types
		FROM `tabCoffee Intake` c LEFT JOIN `tabCoffee Intake Item` i ON i.parent = c.name
		WHERE c.docstatus = 1 AND c.sales_order IN %(s)s
		GROUP BY c.name ORDER BY c.posting_date, c.name""", {"s": tuple(so_map)}, as_dict=True)
	mill = {}
	for o in frappe.get_all("Outturn Statement",
			filters={"custom_source_sales_order": ["in", list(so_map)], "docstatus": 1},
			fields=["name", "custom_source_sales_order", "parchment_weight", "initial_weight", "output_weight"],
			limit_page_length=0):
		m = mill.setdefault(o.custom_source_sales_order, frappe._dict(milled_kg=0, input_kg=0, clean_kg=0, outturns=[]))
		m.milled_kg += flt(o.parchment_weight)
		# Input Weight = received − empty bags; older outturns may not have it
		m.input_kg += flt(o.initial_weight) or flt(o.parchment_weight)
		m.clean_kg += flt(o.output_weight)
		m.outturns.append(o.name)

	growers, keys = {}, ("deliveries", "bags", "received_kg", "milled_kg", "input_kg", "clean_kg", "at_mill_kg")
	seen = set()
	for r in intakes:
		so = so_map[r.sales_order]
		g = growers.setdefault(so.customer, frappe._dict(customer=so.customer, customer_name=so.customer_name,
			deliveries=0, bags=0, received_kg=0, milled_kg=0, input_kg=0, clean_kg=0, at_mill_kg=0,
			last_delivery=None, bookings={}, rows=[]))
		g.deliveries += 1
		g.bags += cint(r.bags)
		g.received_kg += flt(r.kg)
		g.last_delivery = max(str(g.last_delivery or r.posting_date), str(r.posting_date))
		m = mill.get(so.name) or frappe._dict(milled_kg=0, input_kg=0, clean_kg=0, outturns=[])
		b = g.bookings.setdefault(so.name, frappe._dict(sales_order=so.name, outturn=so.custom_outturn_number,
			received_kg=0, milled_kg=m.milled_kg, input_kg=m.input_kg, clean_kg=m.clean_kg, outturns=m.outturns))
		b.received_kg += flt(r.kg)
		if so.name not in seen:
			seen.add(so.name)
			g.milled_kg += m.milled_kg
			g.input_kg += m.input_kg
			g.clean_kg += m.clean_kg
		g.rows.append({"name": r.name, "date": r.posting_date, "sales_order": so.name,
			"outturn": so.custom_outturn_number, "ticket": r.weighbridge_ticket, "bags": cint(r.bags),
			"kg": flt(r.kg), "types": [t for t in (r.types or "").split("\n") if t]})
	out = []
	for g in growers.values():
		for b in g.bookings.values():
			b.at_mill_kg = max(0, b.received_kg - b.milled_kg)
			b.loss_pct = _loss(b.input_kg, b.clean_kg)
			g.at_mill_kg += b.at_mill_kg
		g.loss_pct = _loss(g.input_kg, g.clean_kg)
		g.bookings = list(g.bookings.values())
		out.append(g)
	out.sort(key=lambda g: (g.customer_name or g.customer).lower())
	totals = {k: sum(flt(g[k]) for g in out) for k in keys}
	totals["loss_pct"] = _loss(totals["input_kg"], totals["clean_kg"])
	totals["growers"] = len(out)
	return {"growers": out, "totals": totals}


def _loss(input_kg, clean_kg):
	"""Milling loss on Input Weight, the outturn's own rule; None until something is milled."""
	return round((flt(input_kg) - flt(clean_kg)) / flt(input_kg) * 100, 1) if flt(input_kg) else None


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


# ── the shared outgrower virtual bin ─────────────────────────────────────────


def short_type(item_code):
	"""P1 / P2 / ... for a parchment item (outgrower -OG variants included)."""
	t = (item_code or "").replace("Coffee Parchment-", "").replace("Coffee Parchment ", "")
	suffix = frappe.db.get_single_value("Coffee Settings", "endebess_og_suffix") or "-OG"
	return t[: -len(suffix)] if suffix and t.endswith(suffix) else t


def _og_bin():
	return frappe.db.get_single_value("Coffee Settings", "outgrower_bin_warehouse")


@frappe.whitelist()
def get_outgrower_bin():
	"""Every outgrower intake still in the virtual bin: outturn, grower, type, bags, kg."""
	wh = _og_bin()
	if not wh:
		return {"warehouse": None, "rows": [], "types": [], "total_kg": 0, "total_bags": 0}
	intakes = frappe.get_all("Coffee Intake",
		filters={"docstatus": 1, "received_into": wh, "mill_stock_entry": ["is", "not set"]},
		fields=["name", "sales_order", "outturn_number", "customer", "posting_date"],
		order_by="posting_date asc, creation asc", limit_page_length=0)
	items = frappe.get_all("Coffee Intake Item", filters={"parent": ["in", [i.name for i in intakes] or [""]]},
		fields=["parent", "parchment_type", "bags", "qty_kg", "net_kg"], limit_page_length=0)
	by = {}
	for it in items:
		by.setdefault(it.parent, []).append(it)
	rows, types = [], {}
	for i in intakes:
		lines = []
		for it in by.get(i.name, []):
			kg = flt(it.net_kg) if flt(it.net_kg) > 0 else flt(it.qty_kg)
			t = short_type(it.parchment_type)
			lines.append({"type": t, "bags": cint(it.bags), "kg": kg})
			tt = types.setdefault(t, {"type": t, "bags": 0, "kg": 0})
			tt["bags"] += cint(it.bags)
			tt["kg"] += kg
		rows.append({"intake": i.name, "sales_order": i.sales_order, "outturn": i.outturn_number,
			"grower": i.customer, "date": i.posting_date, "lines": lines,
			"bags": sum(x["bags"] for x in lines), "kg": sum(x["kg"] for x in lines)})
	held = flt(frappe.db.sql("select coalesce(sum(actual_qty),0) from tabBin where warehouse=%s", wh)[0][0])
	return {"warehouse": wh, "rows": rows, "types": sorted(types.values(), key=lambda x: x["type"]),
		"total_kg": sum(r["kg"] for r in rows), "total_bags": sum(r["bags"] for r in rows), "held_kg": held}


@frappe.whitelist(methods=["POST"])
def send_to_mill(intake, posting_date=None):
	"""Move one outturn's coffee from the outgrower bin to the dry mill, batch
	by batch (outturn-type), so the outturn mills it as before."""
	from upande_coffee.stock import apply_coffee_defaults

	frappe.has_permission("Stock Entry", "create", throw=True)
	doc = frappe.get_doc("Coffee Intake", intake)
	wh, mill = _og_bin(), frappe.db.get_single_value("Coffee Settings", "dry_mill_warehouse")
	if doc.docstatus != 1 or not doc.intake_stock_entry:
		frappe.throw(_("{0} is not a received intake.").format(intake))
	if doc.mill_stock_entry:
		frappe.throw(_("{0} already went to the mill ({1}).").format(intake, doc.mill_stock_entry))
	if not doc.received_into or doc.received_into == mill:
		frappe.throw(_("{0} was received straight into the dry mill.").format(intake))
	src = frappe.get_all("Stock Entry Detail", filters={"parent": doc.intake_stock_entry, "t_warehouse": doc.received_into},
		fields=["item_code", "qty", "batch_no", "uom", "stock_uom", "conversion_factor"], order_by="idx")
	if not src:
		frappe.throw(_("Nothing from {0} is in {1}.").format(intake, doc.received_into))
	se = frappe.new_doc("Stock Entry")
	se.stock_entry_type = "Material Transfer"
	se.company = doc.company or frappe.db.get_value("Warehouse", mill, "company")
	se.posting_date = posting_date or nowdate()
	se.set_posting_time = 1
	se.posting_time = nowtime()
	se.remarks = _("Outturn {0} ({1}, {2}): outgrower bin to dry mill.").format(
		doc.outturn_number or "?", doc.customer, doc.sales_order)
	for r in src:
		row = {"item_code": r.item_code, "qty": r.qty, "s_warehouse": doc.received_into, "t_warehouse": mill,
			"uom": r.uom or "Kg", "stock_uom": r.stock_uom or "Kg", "conversion_factor": r.conversion_factor or 1,
			"allow_zero_valuation_rate": 1}
		if r.batch_no:
			row.update(batch_no=r.batch_no, use_serial_batch_fields=1)
		se.append("items", row)
	apply_coffee_defaults(se)
	se.insert(ignore_permissions=True)
	se.submit()
	doc.db_set("mill_stock_entry", se.name, update_modified=False)
	return {"stock_entry": se.name, "kg": flt(sum(flt(r.qty) for r in src), 2), "outturn": doc.outturn_number}


# ── estate outturns: allocate the clean coffee to a buyer's sales order ─────


@frappe.whitelist()
def estate_outturns():
	"""Submitted outturns of estate (internal-customer) orders, with their grades and allocation."""
	internal = _internal_customers()
	ots = frappe.db.sql("""select os.name, os.outturn_number, os.output_weight, os.parchment_weight, os.modified,
			os.custom_source_sales_order so, so.customer, os.custom_allocated_customer, os.custom_allocated_sales_order
		from `tabOutturn Statement` os left join `tabSales Order` so on so.name = os.custom_source_sales_order
		where os.docstatus = 1 order by os.modified desc limit 300""", as_dict=True) \
		if frappe.db.has_column("Outturn Statement", "custom_allocated_customer") else []
	ots = [o for o in ots if o.customer in internal or not o.customer]
	grades = {}
	for g in frappe.get_all("Outturn Details", filters={"parent": ["in", [o.name for o in ots] or [""]]},
			fields=["parent", "grade", "net_weight", "no_of_bags"], limit_page_length=0):
		grades.setdefault(g.parent, []).append({"grade": (g.grade or "").replace("Coffee Grade ", ""), "kg": flt(g.net_weight), "bags": cint(g.no_of_bags)})
	return [{"name": o.name, "outturn": o.outturn_number, "clean_kg": flt(o.output_weight),
		"parchment_kg": flt(o.parchment_weight), "date": o.modified, "source_so": o.so,
		"customer": o.custom_allocated_customer, "sales_order": o.custom_allocated_sales_order,
		"grades": grades.get(o.name, [])} for o in ots]


@frappe.whitelist()
def buyer_orders(customer):
	"""Open (submitted, not fully delivered) sales orders of a buyer."""
	return frappe.get_all("Sales Order",
		filters={"customer": customer, "docstatus": 1, "status": ["not in", ["Closed", "Completed"]]},
		fields=["name", "transaction_date", "delivery_date", "grand_total", "currency", "per_delivered"],
		order_by="transaction_date desc", limit_page_length=50)


@frappe.whitelist(methods=["POST"])
def allocate_outturn(outturn, customer=None, sales_order=None):
	"""Allocate an estate outturn's clean coffee to a buyer and their sales order (blank both to clear)."""
	frappe.has_permission("Outturn Statement", "write", outturn, throw=True)
	if sales_order:
		so_customer, so_doc = frappe.db.get_value("Sales Order", sales_order, ["customer", "docstatus"])
		if so_doc != 1:
			frappe.throw(_("{0} is not a submitted sales order.").format(sales_order))
		if customer and so_customer != customer:
			frappe.throw(_("{0} belongs to {1}, not {2}.").format(sales_order, so_customer, customer))
		customer = so_customer
	if customer and frappe.db.get_value("Customer", customer, "is_internal_customer"):
		frappe.throw(_("{0} is the estate itself: choose the buyer.").format(customer))
	doc = frappe.get_doc("Outturn Statement", outturn)
	if doc.docstatus != 1:
		frappe.throw(_("Submit outturn {0} first.").format(outturn))
	grower = doc.get("custom_source_sales_order") and frappe.db.get_value(
		"Sales Order", doc.custom_source_sales_order, "customer")
	if grower and grower not in _internal_customers():
		frappe.throw(_("Outturn {0} is {1}'s coffee, not the estate's.").format(outturn, grower))
	doc.db_set({"custom_allocated_customer": customer or None, "custom_allocated_sales_order": sales_order or None})
	doc.add_comment("Info", _("Allocated to {0}{1}").format(customer or _("nobody"),
		f" / {sales_order}" if sales_order else ""))
	return {"customer": customer, "sales_order": sales_order}


@frappe.whitelist()
def list_buyers():
	"""Customers who can buy estate coffee: everyone but the estate itself and the outgrowers."""
	return frappe.get_all("Customer",
		filters={"disabled": 0, "is_internal_customer": 0, "customer_group": ["!=", "Outgrower"]},
		fields=["name", "customer_name"], order_by="customer_name asc", limit_page_length=0)


@frappe.whitelist(methods=["POST"])
def make_outturn_note(outturn, kind):
	"""Dashboard: the outturn's charges note (milling, handling, bags, transport)
	or its dispatch note (the grower's clean coffee back to them), as a draft."""
	from upande_coffee.upande_coffee.doctype.outturn_statement import outturn_statement as ots

	if kind == "charges":
		name = ots.create_delivery_note(outturn)
	elif kind == "dispatch":
		name = ots.create_dispatch_note(outturn)
	else:
		frappe.throw(_("Unknown note type."))
	return {"name": name, "url": frappe.utils.get_url_to_form("Delivery Note", name)}
