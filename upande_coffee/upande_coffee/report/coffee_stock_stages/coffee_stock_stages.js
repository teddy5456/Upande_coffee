// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.query_reports["Coffee Stock Stages"] = {
	filters: [
		{
			fieldname: "from_date",
			label: __("From (cherry picked / issued)"),
			fieldtype: "Date",
			description: __("Blank = start of the coffee season"),
		},
		{
			fieldname: "to_date",
			label: __("As On"),
			fieldtype: "Date",
			default: frappe.datetime.get_today(),
			reqd: 1,
		},
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		return data && data.bold ? `<b>${value}</b>` : value;
	},
};
