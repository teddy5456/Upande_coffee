# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Read API for the Post Harvest page, workspace and phone tab.

Everything here reads the module's own documents: Harvest Pickup (cherry in),
Drying Assignment (tables), Moisture Reading, Anaerobic Container, Coffee
Settings → Bins, the coffee Sales Order (outturn), Coffee Intake (weighbridge
trips) and Outturn Statement (milling). A "harvest day" is a cherry batch,
CHERRY-<date>."""

import frappe
from frappe import _
from frappe.utils import add_days, cint, date_diff, flt, getdate, now_datetime, today

from upande_coffee import parchment
from upande_coffee.post_harvest import bins as bins_mod
from upande_coffee.post_harvest import moisture, outturn, routes

ROLES = {"System Manager", "Coffee Harvest Manager", "Coffee Harvest User", "Coffee Clerk", "Coffee Receiver"}


def _guard():
	if frappe.session.user == "Guest" or not ROLES & set(frappe.get_roles()):
		frappe.throw(_("You need a coffee role to see Post Harvest."), frappe.PermissionError)


def _s():
	return frappe.get_cached_doc("Coffee Settings")


def _qty(warehouses, items=None):
	"""{warehouse: {item: kg}}."""
	warehouses = [w for w in warehouses if w]
	if not warehouses:
		return {}
	filters = {"warehouse": ["in", warehouses], "actual_qty": ["!=", 0]}
	if items:
		filters["item_code"] = ["in", list(items)]
	out = {}
	for r in frappe.get_all("Bin", filters=filters, fields=["warehouse", "item_code", "actual_qty"]):
		out.setdefault(r.warehouse, {})[r.item_code] = flt(r.actual_qty, 3)
	return out


def _by_type(per_item):
	types = parchment.type_items()
	out = {}
	for item, kg in (per_item or {}).items():
		if item in types and flt(kg):
			out[types[item]] = flt(out.get(types[item], 0) + kg, 2)
	return out


def _containers():
	return frappe.get_all("Anaerobic Container", filters={"active": 1},
		fields=["name", "warehouse", "capacity_kg", "current_batch", "cherry_kg", "filled_on"], order_by="name")


def _grades():
	return [
		{"grade": p.name, "item": p.item, "route": routes.route_for_type(p.name),
			"kg_per_debe": flt(p.kg_per_debe), "drying_type": p.drying_coffee_type or p.name}
		for p in frappe.get_all("Parchment Type", fields=["name", "item", "kg_per_debe", "drying_coffee_type"], order_by="name")
		if p.item
	]


@frappe.whitelist()
def options():
	_guard()
	s = _s()
	return {
		"grades": _grades(),
		"routes": {k: sorted(v) for k, v in routes.ROUTE_TYPES.items()},
		"coffee_types": [o for o in (frappe.get_meta("Drying Table Entry").get_field("coffee_type").options or "").split("\n") if o],
		"tables": frappe.get_all("Drying Table", fields=["name", "capacity_debes", "status"], order_by="name"),
		"containers": _containers(),
		"bins": bins(),
		"clean_grades": frappe.get_all("Item", filters={"item_group": "Coffee-Grades", "disabled": 0}, pluck="name", order_by="name"),
		"target_moisture": flt(s.target_moisture_pct) or 12,
		"bag_tare_kg": flt(s.bag_tare_kg) if s.bag_tare_kg is not None else 0.6,
		"milling_code": outturn.CODE,
		"outturn": outturn.preview(),
	}


# ── drying tables ───────────────────────────────────────────────────────────
def _open_rows():
	"""Rows of Drying Assignments still on the tables (not submitted)."""
	return frappe.db.sql(
		"""select e.drying_table, e.coffee_type, e.route, e.anaerobic_container, e.debes_quantity debes, e.initial_weight_kg wet_kg,
			da.name assignment, da.batch, da.start_date, da.drying_status
		from `tabDrying Table Entry` e join `tabDrying Assignment` da on da.name = e.parent
		where e.parenttype = 'Drying Assignment' and da.docstatus = 0 and e.debes_quantity > 0
			and ifnull(e.moved_to_bin, 0) = 0""",
		as_dict=True,
	)


def _trips_off_today():
	"""{table: [{coffee_type, bin, dry_kg}]} from today's trips, per table the trip ticked empty."""
	out = {}
	for t in frappe.db.sql(
		"""select er.parent assignment, er.stock_entry, er.coffee_type, er.target_bin, er.final_weight_kg, er.emptied_tables, er.weighbridge_ticket
		from `tabDrying Early Removal` er join `tabDrying Assignment` da on da.name = er.parent
		where er.parenttype = 'Drying Assignment' and da.docstatus < 2 and er.posting_date = %s
			and ifnull(er.stock_entry, '') != '' and ifnull(er.emptied_tables, '') != ''""", today(), as_dict=True):
		for name in (t.emptied_tables or "").split(","):
			if name.strip():
				out.setdefault(name.strip(), []).append({"coffee_type": t.coffee_type, "bin": t.target_bin,
					"dry_kg": flt(t.final_weight_kg, 2),
					"assignment": t.assignment, "stock_entry": t.stock_entry, "ticket": t.weighbridge_ticket or ""})
	return out


def _states(rows):
	"""{assignment: still_on() and today's trips} for the open assignments on the tables."""
	from upande_coffee.post_harvest import takeoff

	out = {}
	for name in {r.assignment for r in rows}:
		doc = frappe.get_doc("Drying Assignment", name)
		out[name] = {"still": takeoff.still_on(doc), "trips": [
			{"stock_entry": t.stock_entry, "coffee_type": t.coffee_type, "dry_kg": flt(t.final_weight_kg, 2),
				"bin": t.target_bin, "posting_date": str(t.posting_date or ""), "ticket": t.weighbridge_ticket or ""}
			for t in takeoff.trips(doc) if t.stock_entry and str(t.posting_date) == today()]}
	return out


def _is_coming_off(state, x):
	v = state[x.assignment]["still"].get(x.coffee_type) or {}
	return flt(v.get("taken_wet")) > 0 and bool(v.get("tables_on"))


@frappe.whitelist()
def tables():
	"""Each drying table: what is on it (harvest day, type, route, debes, wet kg, days), latest moisture,
	ready or not, coming off (a trip took some of its coffee), off today (trips that emptied it), over limit."""
	_guard()
	target = flt(_s().target_moisture_pct) or 12
	limit = cint(_s().flag_table_after_days) or 21
	rows = _open_rows()
	state = _states(rows)
	off = _trips_off_today()
	lines = {}
	for r in rows:
		lines.setdefault(r.drying_table, []).append(r)
	out = []
	for t in frappe.get_all("Drying Table", fields=["name", "capacity_debes", "status", "latest_moisture_pct", "latest_moisture_at"]):
		on = lines.get(t.name, [])
		debes = sum(flt(x.debes) for x in on)
		oldest = min((x.start_date for x in on if x.start_date), default=None)
		has_reading = bool(on and t.latest_moisture_at)
		days = date_diff(today(), oldest) if oldest else None
		out.append({
			"table": t.name,
			"capacity": flt(t.capacity_debes),
			"maintenance": t.status == "Under Maintenance",
			"debes": flt(debes, 2),
			"wet_kg": flt(sum(flt(x.wet_kg) for x in on), 2),
			"room": max(0.0, flt(t.capacity_debes) - debes) if t.capacity_debes else None,
			"days": days,
			"over_limit": bool(days is not None and days > limit),
			"coming_off": any(_is_coming_off(state, x) for x in on),
			"off_today": off.get(t.name, []),
			"moisture": flt(t.latest_moisture_pct) if has_reading else None,
			"moisture_at": str(t.latest_moisture_at) if has_reading else None,
			"ready": bool(has_reading and flt(t.latest_moisture_pct) <= target),
			"lines": [{"assignment": x.assignment, "batch": x.batch, "harvest_day": str(_day(x.batch) or ""),
				"grade": x.coffee_type, "route": x.route or routes.route_for_type(x.coffee_type), "debes": flt(x.debes),
				"wet_kg": flt(x.wet_kg, 2), "trips_today": [t for t in state[x.assignment]["trips"] if t["coffee_type"] == x.coffee_type],
				"container": x.anaerobic_container, "loaded": str(x.start_date or ""), "status": x.drying_status} for x in on],
		})
	return sorted(out, key=lambda r: (len(r["table"]), r["table"]))


@frappe.whitelist()
def tables_summary():
	"""The Drying board's KPI line."""
	_guard()
	rows = tables()
	today_kg = frappe.db.sql(
		"""select coalesce(sum(er.final_weight_kg), 0) from `tabDrying Early Removal` er
		join `tabDrying Assignment` da on da.name = er.parent
		where er.parenttype = 'Drying Assignment' and da.docstatus < 2 and er.posting_date = %s
			and ifnull(er.stock_entry, '') != ''""", today())[0][0]
	return {
		"wet_on_tables_kg": flt(sum(r["wet_kg"] for r in rows), 1),
		"tables_with_coffee": sum(1 for r in rows if r["debes"] > 0),
		"dry_into_bins_today_kg": flt(today_kg, 1),
		"tables_over_limit": sum(1 for r in rows if r["over_limit"]),
	}


@frappe.whitelist()
def moisture_history(table, limit=30):
	_guard()
	return moisture.history(table, cint(limit) or 30)


# ── harvest days ────────────────────────────────────────────────────────────
def _day(batch):
	return outturn._batch_day(batch)


@frappe.whitelist()
def harvest_days(days=30):
	"""One row per harvest day (cherry batch): pickups, debes and kg received, cherry still waiting in the
	wet mill or in containers, debes on the tables by route, and the dry parchment that came off."""
	_guard()
	s = _s()
	since = add_days(today(), -(cint(days) or 30))
	pick = frappe.db.sql(
		"""select date, count(*) pickups, coalesce(sum(total_buckets),0) buckets, coalesce(sum(total_weight_kg),0) kg
		from `tabHarvest Pickup` where docstatus = 1 and date >= %s group by date""", since, as_dict=True)
	out = {}
	for p in pick:
		out[str(p.date)] = {"name": f"CHERRY-{p.date}", "lot_date": str(p.date), "pickups": p.pickups,
			"buckets": flt(p.buckets), "received_kg": flt(p.kg, 2)}
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	conts = _containers()
	for key, row in out.items():
		batch = row["name"]
		exists = frappe.db.exists("Batch", batch)
		row["waiting_kg"] = flt(get_batch_qty(batch_no=batch, warehouse=s.wet_mill_warehouse), 2) if exists else 0
		row["containers_kg"] = flt(sum(flt(c.cherry_kg) for c in conts if c.current_batch == batch), 2)
		das = frappe.get_all("Drying Assignment", filters={"batch": batch, "docstatus": ["<", 2]},
			fields=["name", "docstatus", "drying_status", "total_debes", "total_final_weight_kg"])
		route_debes = {"Wet Mill": 0, "Aerobic": 0, "Anaerobic": 0}
		for e in frappe.get_all("Drying Table Entry", filters={"parent": ["in", [d.name for d in das] or [""]],
				"parenttype": "Drying Assignment"}, fields=["route", "coffee_type", "debes_quantity"]):
			r = e.route or routes.route_for_type(e.coffee_type) or "Wet Mill"
			route_debes[r] = route_debes.get(r, 0) + flt(e.debes_quantity)
		row.update({
			"wet_mill_debes": route_debes["Wet Mill"], "aerobic_debes": route_debes["Aerobic"],
			"anaerobic_debes": route_debes["Anaerobic"],
			"debes_on_tables": flt(sum(flt(d.total_debes) for d in das if d.docstatus == 0), 2),
			"parchment_kg": flt(sum(flt(d.total_final_weight_kg) for d in das if d.docstatus == 1), 2),
			"assignments": [d.name for d in das],
		})
		if row["waiting_kg"] > 0.001:
			row["status"] = "Waiting"
		elif row["debes_on_tables"]:
			row["status"] = "Drying"
		elif row["parchment_kg"]:
			row["status"] = "Off the tables"
		else:
			row["status"] = "Received"
	return sorted(out.values(), key=lambda r: r["lot_date"], reverse=True)


@frappe.whitelist()
def harvest_day(batch):
	_guard()
	day = _day(batch)
	pickups = frappe.get_all("Harvest Pickup", filters={"date": day, "docstatus": 1},
		fields=["name", "total_weight_kg", "total_buckets", "tractor", "weighbridge_ticket"], order_by="name")
	blocks = frappe.db.sql("""select d.block, sum(d.bucket_count) debes, sum(d.weight_kg) kg
		from `tabHarvest Pickup Detail` d join `tabHarvest Pickup` p on p.name = d.parent
		where p.date = %s and p.docstatus = 1 group by d.block order by d.block""", day, as_dict=True) \
		if frappe.db.has_column("Harvest Pickup Detail", "bucket_count") else []
	das = frappe.get_all("Drying Assignment", filters={"batch": batch, "docstatus": ["<", 2]},
		fields=["name", "docstatus", "drying_status", "start_date", "end_date", "total_debes", "total_initial_weight_kg",
			"total_final_weight_kg", "yield_percentage"], order_by="start_date, creation")
	for d in das:
		d["rows"] = frappe.get_all("Drying Table Entry", filters={"parent": d.name, "parenttype": "Drying Assignment"},
			fields=["drying_table", "route", "coffee_type", "debes_quantity", "initial_weight_kg", "anaerobic_container"],
			order_by="idx")
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	waiting = flt(get_batch_qty(batch_no=batch, warehouse=_s().wet_mill_warehouse), 2) \
		if frappe.db.exists("Batch", batch) else 0
	open_debes = sum(flt(d.total_debes) for d in das if d.docstatus == 0)
	off = sum(flt(d.total_final_weight_kg) for d in das if d.docstatus == 1)
	status = "Waiting" if waiting > 0.001 else "Drying" if open_debes else "Off the tables" if off else "Received"
	return {"batch": batch, "day": str(day or ""), "waiting_kg": waiting, "status": status, "pickups": pickups,
		"blocks": blocks, "assignments": das, "containers": [c for c in _containers() if c.current_batch == batch]}


# ── bins ────────────────────────────────────────────────────────────────────
@frappe.whitelist()
def bins(include_inactive=0):
	"""Every bin with its type, what it holds and the room left. Without a Bins table, every BIN warehouse."""
	_guard()
	rows = bins_mod.bin_rows(active_only=not cint(include_inactive))
	if not rows and not bins_mod.bin_rows(active_only=False):
		rows = [frappe._dict(warehouse=w, parchment_type=None, capacity_kg=0, active=1) for w in parchment.bin_warehouses()]
	q = _qty([r.warehouse for r in rows], parchment.type_items())
	items = {g["grade"]: g["item"] for g in _grades()}
	out = []
	for r in rows:
		held = q.get(r.warehouse, {})
		own = items.get(r.parchment_type)
		kg = flt(held.get(own), 2) if own else flt(sum(held.values()), 2)
		generic = _s().parchment_item
		ungraded = flt(held.get(generic), 2) if own and generic else 0
		# ungraded parchment is not "another grade": it has none yet (shown on its own)
		other = {k: v for k, v in held.items() if k not in (own, generic) and v} if own else {}
		cap = flt(r.capacity_kg)
		out.append({"name": r.warehouse, "warehouse": r.warehouse, "parchment_type": r.parchment_type, "active": r.active,
			"capacity_kg": cap, "kg": kg, "room": flt(cap - kg - sum(other.values()) - ungraded, 2) if cap else None,
			"fill_pct": flt(100 * (kg + sum(other.values()) + ungraded) / cap, 1) if cap else None,
			"other_items": other, "ungraded_kg": ungraded, "by_type": _by_type(held)})
	return out


@frappe.whitelist()
def suggest_bins(parchment_type, kg=0):
	_guard()
	return bins_mod.suggest(parchment_type, flt(kg))


# ── dry mill ────────────────────────────────────────────────────────────────
def _orders(filters_sql="", args=(), limit=50):
	rows = frappe.db.sql(
		f"""select so.name, so.docstatus, so.company, so.custom_outturn_number outturn_number, so.customer,
			so.transaction_date booking_date, so.custom_harvest_date harvest_date,
			coalesce(c.is_internal_customer, 0) internal
		from `tabSales Order` so left join `tabCustomer` c on c.name = so.customer
		where so.docstatus < 2 and coalesce(so.custom_outturn_number, '') != '' {filters_sql}
		order by so.creation desc limit %s""",
		(*args, cint(limit) or 50), as_dict=True)
	from upande_coffee.post_harvest.trips import order_totals
	from upande_coffee.selling_hooks import _harvest_week

	for r in rows:
		t = order_totals(r.name)
		mo = frappe.db.get_value("Outturn Statement", {"custom_source_sales_order": r.name, "docstatus": 1},
			["name", "output_weight", "outturn_pct"], as_dict=True)
		r.update({
			"owner_type": "Estate" if r.internal else "Outgrower",
			"season_week": _harvest_week(r.harvest_date) if r.harvest_date else None,
			"trips": t.trips, "gross_kg": flt(t.gross, 2), "bags": cint(t.bags), "net_kg": flt(t.net, 2),
			"gain_loss_kg": flt(t.gl, 2), "milled_kg": flt(mo.output_weight, 2) if mo else 0,
			# outturns saved before outturn_pct existed: worked out here
			"outturn_pct": (flt(mo.outturn_pct, 2) or (flt(100 * flt(mo.output_weight) / flt(t.net), 2) if flt(t.net) else 0))
				if mo else 0, "outturn_statement": mo.name if mo else None,
			"status": "Milled" if mo else ("Receiving" if t.trips else "Booked"),
		})
	return rows


@frappe.whitelist()
def bookings(status=None, limit=50):
	_guard()
	rows = _orders(limit=limit)
	return [r for r in rows if not status or r.status == status]


@frappe.whitelist()
def booking(name):
	_guard()
	so = frappe.get_doc("Sales Order", name)
	so.check_permission("read")
	intakes = frappe.get_all("Coffee Intake", filters={"sales_order": name, "docstatus": ["<", 2]},
		fields=["name", "docstatus", "posting_date", "weighbridge_ticket", "is_internal"], order_by="creation")
	for i in intakes:
		i["rows"] = frappe.get_all("Coffee Intake Item", filters={"parent": i.name, "parenttype": "Coffee Intake"},
			fields=["parchment_type", "source_warehouse", "bags", "gross_kg", "tare_kg", "net_kg", "empty_bin", "book_kg",
				"gain_loss_kg", "qty_kg"], order_by="idx")
		for k in ("gross_kg", "tare_kg", "net_kg", "gain_loss_kg"):
			i[k] = flt(sum(flt(r[k]) for r in i["rows"]), 2)
		i["bags"] = sum(cint(r.bags) for r in i["rows"])
	mo = frappe.db.get_value("Outturn Statement", {"custom_source_sales_order": name, "docstatus": ["<", 2]}, "name")
	milling = None
	if mo:
		d = frappe.get_doc("Outturn Statement", mo)
		milling = {"name": d.name, "docstatus": d.docstatus, "input_kg": flt(d.parchment_weight), "output_kg": flt(d.output_weight),
			"outturn_pct": flt(d.get("outturn_pct")), "loss_pct": flt(d.milling_loss),
			"outputs": [{"item": r.grade, "bags": r.no_of_bags, "pockets": r.no_of_pockets, "kg": flt(r.net_weight),
				"share_pct": flt(100 * flt(r.net_weight) / flt(d.output_weight), 1) if flt(d.output_weight) else 0}
				for r in d.table_cyvh]}
	received = {}
	for i in intakes:
		if i.docstatus == 1:
			for r in i["rows"]:
				t = parchment.type_items().get(r.parchment_type, r.parchment_type)
				received[t] = flt(received.get(t, 0) + (flt(r.net_kg) or flt(r.qty_kg)), 2)
	head = _orders("and so.name = %s", (name,), 1)
	return {"booking": head[0] if head else {"name": name}, "receipts": intakes, "milling": milling,
		"received_by_grade": received}


@frappe.whitelist()
def outturn_preview(harvest_date=None, transaction_date=None, customer=None):
	_guard()
	return outturn.preview(harvest_date, transaction_date, customer)


# ── the whole factory ───────────────────────────────────────────────────────
def _stages():
	s = _s()
	conts = _containers()
	wh = [s.wet_mill_warehouse, s.drying_tables_warehouse, s.dry_mill_warehouse, s.milled_store_warehouse,
		*[c.warehouse for c in conts]]
	return s, conts, _qty(wh)


@frappe.whitelist()
def overview(days=14):
	"""Stock at each stage, harvest days, tables, bins and the dry mill at a glance."""
	_guard()
	days = cint(days) or 14
	s, conts, q = _stages()
	tbl = tables()
	bin_list = bins()
	clean = {k: v for k, v in (q.get(s.milled_store_warehouse) or {}).items() if v}
	received = frappe.db.sql("select coalesce(sum(total_weight_kg),0) from `tabHarvest Pickup` where docstatus=1 and date>=%s",
		add_days(today(), -days))[0][0]
	orders = _orders(limit=100)
	bins_by_type = {}
	for b in bin_list:
		for t, kg in b["by_type"].items():
			bins_by_type[t] = flt(bins_by_type.get(t, 0) + kg, 2)
	return {
		"as_of": str(now_datetime()),
		"days": days,
		"target_moisture": flt(s.target_moisture_pct) or 12,
		"pipeline": {
			"received_kg": flt(received, 2),
			"cherry_wet_mill_kg": flt((q.get(s.wet_mill_warehouse) or {}).get(s.cherry_item), 2),
			"cherry_anaerobic_kg": flt(sum(flt((q.get(c.warehouse) or {}).get(s.cherry_item)) for c in conts), 2),
			"debes_on_tables": flt(sum(t["debes"] for t in tbl), 2),
			"tables_in_use": sum(1 for t in tbl if t["debes"]),
			"tables_ready": sum(1 for t in tbl if t["ready"]),
			"tables_total": len(tbl),
			"tables_by_grade": _by_type(q.get(s.drying_tables_warehouse)),
			"bins_by_grade": bins_by_type,
			"dry_mill_by_grade": _by_type(q.get(s.dry_mill_warehouse)),
			"clean_by_item": clean,
			"clean_kg": flt(sum(clean.values()), 2),
			"generic_parchment_kg": flt(sum(flt((q2 or {}).get(s.parchment_item)) for q2 in
				_qty([b["warehouse"] for b in bin_list] + [s.dry_mill_warehouse], [s.parchment_item]).values()), 2)
				if s.parchment_item else 0,
		},
		"lots": harvest_days(days),
		"tables": tbl,
		"bins": bin_list,
		"containers": conts,
		"bookings": [o for o in orders if o.status != "Milled"],
		"all_bookings": orders,
		"milled": [{"name": o.outturn_statement, "booking": o.name, "outturn_number": o.outturn_number,
			"owner_type": o.owner_type, "customer": o.customer, "milling_date": frappe.db.get_value(
				"Outturn Statement", o.outturn_statement, "modified"), "input_kg": o.net_kg, "output_kg": o.milled_kg,
			"outturn_pct": o.outturn_pct} for o in orders if o.outturn_statement][:10],
	}


@frappe.whitelist()
def stock_trace(days=30):
	"""Kilos through each step in the period."""
	_guard()
	since = add_days(today(), -(cint(days) or 30))
	one = lambda sql: flt(frappe.db.sql(sql, since)[0][0], 2)  # noqa: E731
	return {
		"since": since,
		"received_kg": one("select coalesce(sum(total_weight_kg),0) from `tabHarvest Pickup` where docstatus=1 and date>=%s"),
		"loaded_wet_kg": one("select coalesce(sum(total_initial_weight_kg),0) from `tabDrying Assignment` where docstatus<2 and start_date>=%s"),
		"off_wet_kg": one("select coalesce(sum(total_initial_weight_kg),0) from `tabDrying Assignment` where docstatus=1 and end_date>=%s"),
		"off_parchment_kg": one("select coalesce(sum(total_final_weight_kg),0) from `tabDrying Assignment` where docstatus=1 and end_date>=%s"),
		"to_mill_net_kg": one("""select coalesce(sum(case when i.net_kg > 0 then i.net_kg else i.qty_kg end),0)
			from `tabCoffee Intake Item` i join `tabCoffee Intake` c on c.name=i.parent where c.docstatus=1 and c.posting_date>=%s"""),
		"gain_loss_kg": one("""select coalesce(sum(i.gain_loss_kg),0) from `tabCoffee Intake Item` i
			join `tabCoffee Intake` c on c.name=i.parent where c.docstatus=1 and c.posting_date>=%s"""),
		"milled_in_kg": one("select coalesce(sum(parchment_weight),0) from `tabOutturn Statement` where docstatus=1 and date(modified)>=%s"),
		"milled_out_kg": one("select coalesce(sum(output_weight),0) from `tabOutturn Statement` where docstatus=1 and date(modified)>=%s"),
	}


@frappe.whitelist()
def workspace_summary():
	"""The Post Harvest workspace's figures, kept light."""
	_guard()
	s, conts, q = _stages()
	tbl = tables()
	bin_list = bins()
	orders = _orders(limit=200)
	open_o = [o for o in orders if o.status != "Milled"]
	last = next(({"outturn_number": o.outturn_number, "outturn_pct": o.outturn_pct} for o in orders if o.outturn_statement), None)
	counts = {dt: frappe.db.count(dt, {"docstatus": ["<", 2]}) for dt in
		("Harvest Pickup", "Drying Assignment", "Moisture Reading", "Anaerobic Container", "Coffee Intake", "Outturn Statement")}
	return {
		"cherry_waiting_kg": flt((q.get(s.wet_mill_warehouse) or {}).get(s.cherry_item), 1),
		"containers_kg": flt(sum(flt(c.cherry_kg) for c in conts), 1),
		"tables_in_use": sum(1 for t in tbl if t["debes"]), "tables_ready": sum(1 for t in tbl if t["ready"]),
		"debes_on_tables": flt(sum(t["debes"] for t in tbl), 1),
		"no_reading_today": sum(1 for t in tbl if t["debes"] and (not t["moisture_at"] or t["moisture_at"][:10] < today())),
		"in_bins_kg": flt(sum(b["kg"] + sum(b["other_items"].values()) + b["ungraded_kg"] for b in bin_list), 1),
		"mixed_bins": sum(1 for b in bin_list if b["other_items"]),
		"open_outturns": len(open_o), "open_outturn_kg": flt(sum(o.net_kg for o in open_o), 1),
		"last_outturn": last, "target_moisture": flt(s.target_moisture_pct) or 12,
		"next_outturn": outturn.preview().get("number"),
		"counts": counts,
	}
