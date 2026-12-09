// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.query_reports["Bin Movements"] = {
	filters: [
		{ fieldname: "view", label: __("View"), fieldtype: "Select", reqd: 1,
			options: ["Daily balance", "Dry mill trips", "Unweighed moves"], default: "Daily balance" },
		{ fieldname: "from_date", label: __("From"), fieldtype: "Date", reqd: 1,
			default: frappe.datetime.week_start() },
		{ fieldname: "to_date", label: __("To"), fieldtype: "Date", reqd: 1,
			default: frappe.datetime.get_today() },
		{ fieldname: "warehouse", label: __("Bin"), fieldtype: "Link", options: "Warehouse" },
	],
	formatter(value, row, column, data, default_formatter) {
		value = default_formatter(value, row, column, data);
		if (column.fieldname === "flag" && data && data.flag) {
			value = `<span style="color:#b91c1c;font-weight:600">${value}</span>`;
		}
		if (column.fieldname === "awaiting_office" && data && data.awaiting_office) {
			value = `<span style="color:#b45309;font-weight:600">${value}</span>`;
		}
		return value;
	},
};
