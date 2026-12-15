# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""One-off clean-up of stuck Drying Assignment drafts (run once at deploy, dry run first).

    bench --site <site> execute upande_coffee.post_harvest.cleanup_drafts.run                       # dry run
    bench --site <site> execute upande_coffee.post_harvest.cleanup_drafts.run --kwargs "{'dry_run': 0}"

Drafts whose team typed Per Coffee Type removals by hand become trips (one per removal row). Old empty drafts
are deleted. A draft whose trip cannot post is left exactly as it was and listed. The dry run does the same
work inside a savepoint and rolls it back, so what it lists as failing really would fail."""

import frappe
from frappe.utils import flt, getdate

from upande_coffee.post_harvest.takeoff import _take_off, still_on

EMPTY_BEFORE = "2026-12-01"


def _other_modes(name):
	"""Removal data this script does not convert."""
	d = frappe.get_doc("Drying Assignment", name)
	found = []
	if d.get("table_removals"):
		found.append("table_removals")
	if d.get("full_batch_bin_entries") or flt(d.get("full_batch_final_weight")):
		found.append("full batch")
	if d.removal_mode in ("Per Table", "Full Batch") and not d.get("type_removals"):
		found.append(f"removal mode {d.removal_mode}")
	return found


def _is_empty_old(d):
	return (getdate(d.start_date) < getdate(EMPTY_BEFORE) and not d.load_stock_entry
		and not flt(d.total_initial_weight_kg) and not d.get("early_removals")
		and not d.get("type_removals"))


def _convert(name):
	"""type_removals of one draft -> trips. Returns (trips, left_on_tables)."""
	doc = frappe.get_doc("Drying Assignment", name, for_update=True)
	rows = [dict(coffee_type=r.coffee_type, kg=flt(r.final_weight_kg), bin=r.target_bin,
		moisture=r.moisture_pct, ticket=r.weighbridge_ticket) for r in doc.type_removals]
	day = getdate(doc.end_date) if doc.end_date else getdate(doc.modified)
	doc.set("type_removals", [])
	doc.removal_mode = None
	doc.flags.skip_capacity = True
	doc.flags.ignore_permissions = True
	doc.save()  # status re-derives to In Progress; trips below submit the DA if nothing is left

	last = {}
	for i, r in enumerate(rows):
		last[r["coffee_type"]] = i
	done = []
	for i, r in enumerate(rows):
		doc = frappe.get_doc("Drying Assignment", name)
		state = still_on(doc).get(r["coffee_type"])
		tables = state["tables_on"] if state and last[r["coffee_type"]] == i else []
		res = _take_off(name, r["coffee_type"], r["kg"], r["bin"], tables, r["moisture"], day,
			r["ticket"])
		done.append({"type": r["coffee_type"], "date": str(day), "kg": r["kg"], "bin": r["bin"],
			"entry": res["stock_entry"], "warnings": res["warnings"]})
	doc = frappe.get_doc("Drying Assignment", name)
	left = [{"da": name, "type": t, "tables": v["tables_on"]} for t, v in still_on(doc).items() if v["tables_on"]]
	return done, left


def run(dry_run=1):
	dry_run = int(dry_run) if not isinstance(dry_run, bool) else int(dry_run)
	out = {"deleted": [], "converted": [], "skipped": [], "left_on_tables": []}
	drafts = frappe.get_all("Drying Assignment", filters={"docstatus": 0}, pluck="name", order_by="creation")
	for name in drafts:
		other = _other_modes(name)
		if other:
			frappe.throw(f"{name} has {', '.join(other)}: this clean-up only converts Per Coffee Type removals. "
				"Nothing was changed.")
	frappe.flags.skip_drying_capacity = True
	try:
		for name in drafts:
			d = frappe.get_doc("Drying Assignment", name)
			if _is_empty_old(d):
				sp = "cleanup_" + name.replace("-", "_")
				frappe.db.savepoint(sp)
				try:
					frappe.delete_doc("Drying Assignment", name, ignore_permissions=True)
				except Exception as e:
					frappe.db.rollback(save_point=sp)
					out["skipped"].append({"da": name, "reason": str(e)})
					continue
				if dry_run:
					frappe.db.rollback(save_point=sp)
				out["deleted"].append(name)
				continue
			if not d.get("type_removals"):
				continue
			sp = "cleanup_" + name.replace("-", "_")
			frappe.db.savepoint(sp)
			try:
				trips, left = _convert(name)
			except Exception as e:
				frappe.db.rollback(save_point=sp)
				out["skipped"].append({"da": name, "reason": str(e)})
				continue
			if dry_run:
				frappe.db.rollback(save_point=sp)
			out["converted"].append({"da": name, "trips": trips})
			out["left_on_tables"] += left
	finally:
		frappe.flags.skip_drying_capacity = False
	_print(out, dry_run)
	return out


def _print(out, dry_run):
	print("DRY RUN: nothing changed" if dry_run else "DONE")
	for da in out["deleted"]:
		print(f"  delete    {da}")
	for c in out["converted"]:
		for t in c["trips"]:
			print(f"  trip      {c['da']}  {t['type']:<6} {t['date']}  {t['kg']:>9} kg -> {t['bin']}")
			for w in t.get("warnings") or []:
				print(f"            warning: {w}")
	for s in out["skipped"]:
		print(f"  SKIPPED   {s['da']}: {s['reason']}")
	for l in out["left_on_tables"]:
		print(f"  stays on  {l['da']}  {l['type']}: {', '.join(l['tables'])}")
