# Copyright (c) 2026, Upande and contributors
"""Seed values for the Final Quality Analysis Report (coffee cupping).

These are only the FIRST values: the quality team edits Cupping Option and
Cupping Marks Band in the desk afterwards, and the seeder never overwrites a
row that already exists. Nothing else in the app reads these constants for
behaviour — the forms, validation and print read the DB rows.
"""

import frappe

# option list -> values, in the order printed on the paper form
OPTIONS = {
	"Crop Type": ["Late Crop", "Early Crop"],
	"Size": ["Very Bold", "Bold", "Medium Bold", "Medium", "Medium Mixed", "Small", "Very Small"],
	"Colour": ["Bluish", "Brownish", "Brownish Green", "Brownish Grey Green", "Greenish", "Greyish Blue",
		"Greyish Green", "Whitish"],
	"Green Defect": ["Ambers", "Blacks", "Coated", "Diseased", "Foxy", "Green Water Damages", "Heavily Coated",
		"Immatures", "Insect Damaged", "Pulper Damages", "Ragged", "Severe Insect Damaged", "Shrivelled",
		"Slightly Coated", "Sours", "Stinker", "Unevenly Dried"],
	"Roast Type": ["Brilliant", "Bright", "Ordinary", "Dullish", "Dull"],
	"Centre Cut": ["White", "Normal", "Brownish"],
	"Roast Defect": ["Open", "Softs", "Pales"],
	"Acidity": ["Pointed", "Medium", "Light Medium", "Light", "Lacking", "Very Light", "Sharp"],
	"Body": ["Full", "Medium", "Light Medium", "Light", "Harsh", "Lacking"],
	"Taint": ["Earthy", "Slightly Fermented", "Fermented", "Strongly Fermented", "Foul", "Grassy", "Musty", "Onion",
		"Sourish", "Woody"],
	"Flavour Aroma": ["Blackcurrant", "Butter", "Chocolate", "Floral", "Fruity", "Honeyed", "Lemon", "Roasted Nuts",
		"Spicy", "Vanilla"],
	"Cup Quality Label": ["Fair To Good", "Fully FAQ", "FAQ", "FAQ Minus", "Grinders Plus", "Grinder", "Low Grinder",
		"Clean Mbuni", "Unclean Mbuni"],
}

# The Cupping Marks Allocation Guide, top band first.
# TODO(quality team): D= and E++ both print class 6++ on the guide; confirm which applies.
BANDS = [
	("B", 8.1, 8.5, "3", "TOP", "Good Acidity Good Body cup"),
	("B/C", 7.6, 8.0, "3-", "FAQ++", "Medium to Good Body Acidity"),
	("C+", 7.0, 7.5, "4+", "FAQ+", "MBA (Medium Body Acidity)"),
	("C", 6.5, 6.9, "4", "FAQ", "MBLMA / LMBMA (Medium Body Light Medium Acidity)"),
	("C/D", 6.0, 6.4, "4-", "ABOUT FAQ", "LMBA (Light Medium Body Acidity)"),
	("D+", 5.0, 5.9, "5+", "ABOVE FAQ- (Minus)", "LBA (Light Body and Acidity)"),
	("D", 4.5, 4.9, "5", "FAQ- (Minus)", "LBA (Light Body and Acidity)"),
	("D-", 4.0, 4.4, "5-", "BELOW FAQ- (Minus)", "FAIR"),
	("D=", 3.5, 3.9, "6++", "GRINDER ++ (Plus Plus)", "ABOUT FAIR"),
	("E++", 3.1, 3.4, "6++", "GRINDER ++ (Plus Plus)", "ABOUT FAIR"),
	("E+", 2.6, 3.0, "6+", "GRINDER + (Plus)", "FAIR"),
	("E", 2.0, 2.5, "6", "GRINDER", "POOR TO FAIR"),
	("E-", 1.1, 1.9, "6-", "GRINDER - (Minus)", "POOR TO FAIR"),
	("E=", 0.0, 1.0, "7", "GRINDER = (Minus)", "POOR"),
]
BAND_KEYS = ("score", "mark_from", "mark_to", "cbk_class", "quality", "cup_description")

# Which Cup Quality Labels agree with a class: a first guess for the quality
# team to correct in the desk (Cupping Marks Band → Matching cup labels).
LABEL_MATCH = {
	"3": ["Fair To Good", "Fully FAQ"], "3-": ["Fair To Good", "Fully FAQ"],
	"4+": ["Fully FAQ", "FAQ"], "4": ["FAQ"], "4-": ["FAQ", "FAQ Minus"],
	"5+": ["FAQ Minus"], "5": ["FAQ Minus"], "5-": ["FAQ Minus"],
	"6++": ["Grinders Plus"], "6+": ["Grinders Plus"], "6": ["Grinder"], "6-": ["Grinder"],
	"7": ["Low Grinder", "Clean Mbuni", "Unclean Mbuni"],
}

# grades on the paper form, in its order
GRADES = ["AA", "AB", "PB", "C", "E", "TT", "T", "HE", "UG", "UG1", "UG2", "UG3", "SB", "MH", "ML"]


def option_name(option_list, value):
	return "{0}-{1}".format(option_list, value)


def band_dicts():
	return [dict(zip(BAND_KEYS, b), sort_order=i + 1) for i, b in enumerate(BANDS)]


def seed_cupping_lists():
	"""Insert every missing Cupping Option and Cupping Marks Band. Never overwrites."""
	if not frappe.db.table_exists("Cupping Option") or not frappe.db.table_exists("Cupping Marks Band"):
		return
	for lst, values in OPTIONS.items():
		for i, v in enumerate(values):
			if not frappe.db.exists("Cupping Option", option_name(lst, v)):
				frappe.get_doc({"doctype": "Cupping Option", "option_list": lst, "value": v, "sort_order": i + 1}).insert(
					ignore_permissions=True)
	for b in band_dicts():
		if frappe.db.exists("Cupping Marks Band", b["score"]):
			continue
		doc = frappe.get_doc(dict(b, doctype="Cupping Marks Band"))
		for label in LABEL_MATCH.get(b["cbk_class"], []):
			doc.append("matching_cup_labels", {"option": option_name("Cup Quality Label", label)})
		doc.insert(ignore_permissions=True)
