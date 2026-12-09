// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.query_reports["Kg per Debe by Block"] = {
	filters: [
		{ fieldname: "from_date", label: __("From"), fieldtype: "Date", reqd: 1,
			default: frappe.datetime.add_days(frappe.datetime.get_today(), -28) },
		{ fieldname: "to_date", label: __("To"), fieldtype: "Date", reqd: 1,
			default: frappe.datetime.get_today() },
	],
};
