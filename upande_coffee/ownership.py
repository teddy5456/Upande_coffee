# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Whose coffee is it: the estate's own, or an outgrower's held by Kaitet.

An outturn belongs to the owner of the order(s) it milled: an internal
customer = the estate, any other customer = that outgrower. When Coffee
Settings → Outgrower Clean Store is set, outgrowers' milled grades are kept
there and the estate's in the Milled Store, so a stock balance alone says
whose coffee it is. Within the outgrower store the batch ({outturn}-{grade})
says which grower and lot."""

import frappe
from frappe import _
from frappe.utils import flt


def internal_customers():
	return set(frappe.get_all("Customer", filters={"is_internal_customer": 1}, pluck="name"))


def _orders_of(doc):
	"""[(sales order, parchment kg)] the outturn milled."""
	if doc.get("outturn_type") == "Super Outturn":
		return [(r.sales_order, flt(r.parchment_weight)) for r in doc.get("component_bookings") or [] if r.get("sales_order")]
	so = doc.get("custom_source_sales_order")
	return [(so, flt(doc.get("parchment_weight")))] if so else []


def outturn_owners(doc, internal=None):
	"""{"estate": share, "<grower>": share, "unassigned": share}, shares of the outturn's output (sum to 1)."""
	internal = internal if internal is not None else internal_customers()
	orders = _orders_of(doc)
	if not orders:
		return {"unassigned": 1.0}
	cust = dict(frappe.get_all("Sales Order", filters={"name": ["in", [o for o, _w in orders]]},
		fields=["name", "customer"], as_list=True))
	weights = {}
	for so, kg in orders:
		c = cust.get(so)
		key = "unassigned" if not c else ("estate" if c in internal else c)
		weights[key] = weights.get(key, 0) + (kg if kg > 0 else 1)
	total = sum(weights.values()) or 1
	return {k: v / total for k, v in weights.items()}


def is_outgrower_outturn(doc, internal=None):
	owners = outturn_owners(doc, internal)
	return bool(owners) and all(k not in ("estate", "unassigned") for k in owners)


def clean_warehouses():
	s = frappe.get_cached_doc("Coffee Settings")
	return [w for w in (s.milled_store_warehouse, s.get("outgrower_clean_warehouse")) if w]


def clean_store_for(doc):
	"""Where an outturn's grades go when it is milled."""
	s = frappe.get_cached_doc("Coffee Settings")
	og = s.get("outgrower_clean_warehouse")
	if not og:
		return s.milled_store_warehouse
	owners = outturn_owners(doc)
	growers = [k for k in owners if k not in ("estate", "unassigned")]
	if growers and len(growers) != len(owners):
		frappe.throw(_("Outturn {0} mixes the estate's coffee with outgrowers' ({1}). Mill them as separate outturns, "
			"so each owner's grades go to their own store.").format(doc.name, ", ".join(growers)))
	return og if growers else s.milled_store_warehouse


def outturn_of_batch(batch_no):
	"""Outturn Statement a clean-coffee batch came from ({outturn name}-{grade})."""
	if not batch_no or "-" not in batch_no:
		return None
	head = batch_no
	while "-" in head:
		head = head.rsplit("-", 1)[0]
		if frappe.db.exists("Outturn Statement", head):
			return head
	return frappe.db.get_value("Outturn Statement", {"outturn_number": batch_no.rsplit("-", 1)[0], "docstatus": 1}, "name")


def _outturn_by_number(ref):
	if not ref:
		return None
	if frappe.db.exists("Outturn Statement", ref):
		return ref
	return frappe.db.get_value("Outturn Statement", {"outturn_number": ref, "docstatus": 1}, "name")


def store_for(batch_no=None, outturn_ref=None):
	"""Clean store an outturn's grades sit in: by batch ({outturn}-{item}),
	else by the outturn number on the row; estate store when unknown."""
	s = frappe.get_cached_doc("Coffee Settings")
	if not s.get("outgrower_clean_warehouse"):
		return s.milled_store_warehouse
	ot = outturn_of_batch(batch_no) or _outturn_by_number(outturn_ref)
	want = s.outgrower_clean_warehouse if ot and is_outgrower_outturn(frappe.get_doc("Outturn Statement", ot)) \
		else s.milled_store_warehouse
	return _where_held(batch_no, want, (s.milled_store_warehouse, s.outgrower_clean_warehouse)) if batch_no else want


def _where_held(batch_no, want, stores):
	"""The store a batch really sits in. Grades milled before the outgrower clean store
	was set up sit in the estate store; the batch name still ties them to their outturn."""
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	if flt(get_batch_qty(batch_no, want)) > 0:
		return want
	for wh in stores:
		if wh and wh != want and flt(get_batch_qty(batch_no, wh)) > 0:
			return wh
	return want


def store_for_batch(batch_no):
	return store_for(batch_no=batch_no)


def _left_in_store(doc):
	"""{item: kg} of an outturn's grades not yet dispatched (for unbatched grade items)."""
	made = {}
	for g in doc.get("table_cyvh") or []:
		item = g.get("item_code") or g.get("grade")
		made[item] = made.get(item, 0) + flt(g.get("net_weight"))
	for r in frappe.db.sql("""select i.item_code, sum(i.stock_qty) qty from `tabDelivery Note Item` i
			join `tabDelivery Note` d on d.name = i.parent
			where d.docstatus = 1 and i.custom_outturn_number in %s group by i.item_code""",
			((doc.name, doc.outturn_number or doc.name),), as_dict=True):
		made[r.item_code] = made.get(r.item_code, 0) - flt(r.qty)
	return {k: v for k, v in made.items() if v > 0.001}


def outgrower_lots(warehouse, internal=None):
	"""Outgrowers' clean coffee in a warehouse: [{outturn, grower, item, batch, qty}]."""
	return [l for l in _all_outgrower_lots(internal) if l["warehouse"] == warehouse]


def _all_outgrower_lots(internal=None):
	"""Outgrowers' clean coffee across the clean stores, outgrower store first.

	Batched grades by batch ({outturn}-{item}). Unbatched grades by what each
	outgrower outturn made less what left on Delivery Notes, placed first in
	the outgrower store, then in the estate store, never beyond the stock."""
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	internal = internal if internal is not None else internal_customers()
	stores = clean_warehouses()[::-1]  # outgrower store (if set) first
	have = {}
	for r in frappe.get_all("Bin", filters={"warehouse": ["in", stores], "actual_qty": [">", 0]},
			fields=["warehouse", "item_code", "actual_qty"]):
		have[(r.warehouse, r.item_code)] = flt(r.actual_qty)
	if not have:
		return []
	items = {i for _w, i in have}
	lots, owner_of = [], {}

	def grower(ot):
		if ot not in owner_of:
			doc = frappe.get_doc("Outturn Statement", ot)
			owners = outturn_owners(doc, internal) if doc.docstatus == 1 else {}
			growers = [k for k in owners if k not in ("estate", "unassigned")]
			owner_of[ot] = (growers[0] if growers and len(growers) == len(owners) else None, doc)
		return owner_of[ot]

	batched = {i for i in items if frappe.db.get_value("Item", i, "has_batch_no")}
	for b in frappe.get_all("Batch", filters={"item": ["in", list(batched) or [""]]}, fields=["name", "item"]):
		ot = outturn_of_batch(b.name)
		if not ot or not grower(ot)[0]:
			continue
		for wh in stores:
			qty = flt(get_batch_qty(batch_no=b.name, warehouse=wh))
			if qty > 0.001:
				lots.append({"warehouse": wh, "outturn": ot, "grower": grower(ot)[0], "item": b.item, "batch": b.name, "qty": qty})
	for ot in frappe.get_all("Outturn Statement", filters={"docstatus": 1}, pluck="name", order_by="creation asc"):
		g, doc = grower(ot)
		if not g:
			continue
		for item, kg in _left_in_store(doc).items():
			if not item or item in batched or item not in items:
				continue
			for wh in stores:
				take = min(kg, have.get((wh, item), 0))
				if take > 0.001:
					have[(wh, item)] -= take
					kg -= take
					lots.append({"warehouse": wh, "outturn": ot, "grower": g, "item": item, "batch": None, "qty": flt(take, 3)})
	return lots


def move_existing(dry_run=1, posting_date=None):
	"""Go-live, once: move outgrowers' grades already in the Milled Store to the
	Outgrower Clean Store. bench execute upande_coffee.ownership.move_existing
	--kwargs "{'dry_run': 0}"."""
	from upande_coffee.stock import apply_coffee_defaults

	s = frappe.get_single("Coffee Settings")
	src, dst = s.milled_store_warehouse, s.get("outgrower_clean_warehouse")
	if not dst:
		frappe.throw(_("Set Coffee Settings → Outgrower Clean Store first."))
	moves = outgrower_lots(src)
	print(f"{len(moves)} lots, {flt(sum(m['qty'] for m in moves), 2)} kg of outgrowers' coffee in {src}")
	for m in moves:
		print(f"  {m['outturn']}  {m['batch'] or m['item']}  {m['qty']} kg")
	if cint_(dry_run) or not moves:
		return moves
	se = frappe.new_doc("Stock Entry")
	se.stock_entry_type = "Material Transfer"
	se.company = frappe.db.get_value("Warehouse", src, "company")
	se.posting_date = posting_date or frappe.utils.nowdate()
	se.set_posting_time = 1
	se.posting_time = frappe.utils.nowtime()
	se.remarks = "Outgrowers' clean coffee to its own store (go-live)"
	for m in moves:
		row = {"item_code": m["item"], "qty": m["qty"], "s_warehouse": src, "t_warehouse": dst,
			"uom": "Kilogram", "allow_zero_valuation_rate": 1}
		if m["batch"]:
			row.update(batch_no=m["batch"], use_serial_batch_fields=1)
		se.append("items", row)
	apply_coffee_defaults(se)
	se.insert(ignore_permissions=True)
	se.submit()
	frappe.db.commit()
	print("posted", se.name)
	return moves


def cint_(v):
	return 1 if str(v).strip().lower() in ("1", "true", "yes") else 0
