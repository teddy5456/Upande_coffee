# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt
"""Coffee Settings → Weighbridge tab: a second door onto Sensor Settings → Weights & Scales.

There is one set of weighing settings, kept on Sensor Settings (the PC app's sync
reads it there). Coffee Settings shows the same fields: they are filled from
Sensor Settings when the form opens, written back to Sensor Settings when Coffee
Settings is saved, and never stored on Coffee Settings itself.

Table rows keep their Sensor Settings names, so an edited row is updated in place
and the fields the PC keeps up to date (last seen, app version, outbox, PIN
reset) are never overwritten by an older copy from the form.
"""

import frappe
from frappe.model import no_value_fields

SENSOR = "Sensor Settings"
FIRST = "weighing_tab"


def fields():
	"""The Weights & Scales fields that Coffee Settings also has, in Sensor Settings order."""
	sensor = frappe.get_meta(SENSOR)
	coffee = frappe.get_meta("Coffee Settings")
	names = [f.fieldname for f in sensor.fields]
	if FIRST not in names:
		return []
	out = []
	for f in sensor.fields[names.index(FIRST) + 1:]:
		if f.fieldtype == "Tab Break":
			break
		if f.fieldtype in no_value_fields and f.fieldtype != "Table":
			continue
		if coffee.has_field(f.fieldname):
			out.append(f)
	return out


def _editable(child_doctype):
	return [
		f.fieldname
		for f in frappe.get_meta(child_doctype).fields
		if f.fieldtype not in no_value_fields and not f.read_only
	]


def load(doc):
	"""Fill Coffee Settings' weighing fields from Sensor Settings."""
	s = frappe.get_doc(SENSOR)
	for f in fields():
		if f.fieldtype == "Table":
			doc.set(f.fieldname, [])
			for r in s.get(f.fieldname) or []:
				row = r.as_dict(no_default_fields=True)
				row["name"] = r.name
				doc.append(f.fieldname, row)
		else:
			doc.set(f.fieldname, s.get(f.fieldname))


def save(doc):
	"""Write Coffee Settings' weighing fields to Sensor Settings, then drop them from Coffee Settings."""
	if not doc.get("weighbridge_loaded"):
		return  # a save that never loaded the tab (e.g. a script setting one value) leaves weighing alone
	s = frappe.get_doc(SENSOR)
	for f in fields():
		if f.fieldtype == "Table":
			existing = {r.name: r for r in s.get(f.fieldname) or []}
			keep = _editable(f.options)
			rows = []
			for r in doc.get(f.fieldname) or []:
				values = {k: r.get(k) for k in keep}
				row = existing.get(r.name)
				if row:
					row.update(values)
					rows.append(row)
				else:
					rows.append(values)
			s.set(f.fieldname, rows)
		else:
			s.set(f.fieldname, doc.get(f.fieldname))
	s.flags.ignore_permissions = True
	s.save()
	clear(doc)


def clear(doc):
	for f in fields():
		doc.set(f.fieldname, [] if f.fieldtype == "Table" else None)
	doc.weighbridge_loaded = 0
