// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.query_reports["Outgrower Coffee Report"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("Milled From"),
			fieldtype: "Date",
			default: frappe.datetime.add_months(frappe.datetime.get_today(), -3),
		},
		{
			fieldname: "to_date",
			label: __("Milled To"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
		},
		{ fieldname: "grower", label: __("Grower"), fieldtype: "Data" },
		{ fieldname: "mill_class", label: __("Class"), fieldtype: "Data", description: __("P1, P2, P3, PL, MBUNI") },
		{ fieldname: "outturn", label: __("Outturn"), fieldtype: "Data" },
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		return data && data.is_total ? `<b>${value}</b>` : value;
	},
};
