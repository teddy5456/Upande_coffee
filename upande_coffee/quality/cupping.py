# Copyright (c) 2026, Upande and contributors
"""Lookups on the Cupping Marks Allocation Guide (Cupping Marks Band rows).

The pick_* functions are pure (they take the band list) so they are testable
without a database; the wrappers read the bands from the DB once per request.
"""

import re

import frappe
from frappe.utils import flt

MAX_MARK = 8.5
NOT_PRESENT = "—"


def pick_mark(bands, mark):
	"""The band for a numeric mark (0–8.5), else None.

	The printed ranges leave gaps (7.5 | 7.6): each lower bound is inclusive and
	a mark belongs to the highest band whose lower bound it meets, so 7.55 → C+.
	"""
	if mark is None or isinstance(mark, bool):
		return None
	try:
		m = float(mark)
	except (TypeError, ValueError):
		return None
	if m != m or m < 0 or m > MAX_MARK:
		return None
	best = None
	for b in bands:
		if m >= flt(b["mark_from"]) - 1e-9 and (best is None or flt(b["mark_from"]) > flt(best["mark_from"])):
			best = b
	return best


def pick_class(bands, cls):
	"""The first band in guide order with this CBK class, else None.

	TODO(quality team): D= and E++ both print class 6++; this returns D= (first).
	"""
	cls = (cls or "").strip()
	if not cls:
		return None
	for b in sorted(bands, key=lambda b: (b.get("sort_order") or 0)):
		if b["cbk_class"] == cls:
			return b
	return None


def bands():
	cache = getattr(frappe.local, "cupping_bands", None)
	if cache is None:
		rows = frappe.get_all("Cupping Marks Band",
			fields=["name", "score", "mark_from", "mark_to", "cbk_class", "quality", "cup_description", "sort_order"],
			order_by="sort_order asc, mark_from desc")
		labels = frappe.get_all("Cupping Option Item", filters={"parenttype": "Cupping Marks Band"},
			fields=["parent", "option"])
		values = dict(frappe.get_all("Cupping Option", fields=["name", "value"], as_list=True))
		for r in rows:
			r["labels"] = [values.get(lb.option, lb.option) for lb in labels if lb.parent == r.name]
		cache = frappe.local.cupping_bands = [dict(r) for r in rows]
	return cache


def clear_cache(*args, **kwargs):
	frappe.local.cupping_bands = None


def band_for_mark(mark):
	return pick_mark(bands(), mark)


def band_for_class(cls):
	return pick_class(bands(), cls)


def classes():
	out = []
	for b in bands():
		if b["cbk_class"] not in out:
			out.append(b["cbk_class"])
	return out


def is_class(cls):
	"""A class from the guide, or a whole CBK class 1–10 (the guide covers only 3–7,
	but real sheets carry e.g. TT 1). Blank is not a class (= not present)."""
	cls = (cls or "").strip()
	return bool(cls) and (cls in classes() or bool(re.fullmatch(r"10|[1-9]", cls)))


def meaning(cls):
	"""'FAQ · MBLMA / LMBMA (…)' for a class, '' when blank or unknown."""
	b = band_for_class(cls)
	return "{0} · {1}".format(b["quality"], b["cup_description"]) if b else ""


def label_agrees(cls, label_value):
	"""True when no judgement is possible (either blank) or any band of this class lists the label."""
	if not cls or not label_value:
		return True
	return any(label_value in b["labels"] for b in bands() if b["cbk_class"] == cls)
