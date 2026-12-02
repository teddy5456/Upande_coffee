// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.ui.form.on("Nursery Monthly Review", {
	setup(frm) {
		frm.set_query("lot", "development", () => ({ filters: { closed: 0 } }));
		frm.set_query("lot", "fertiliser", () => ({ filters: { closed: 0 } }));
	},
	refresh(frm) {
		if (frm.doc.docstatus !== 0) return;
		frm.add_custom_button(__("Load lots"), () => {
			frappe.call({ method: "upande_coffee.coffee_production.nursery.review_rows", freeze: true }).then((r) => {
				frm.clear_table("development");
				(r.message || []).forEach((row) => Object.assign(frm.add_child("development"), row));
				frm.refresh_field("development");
			});
		});
	},
});
frappe.ui.form.on("Nursery Labour Row", {
	man_days: (frm, cdt, cdn) => cost(cdt, cdn),
	rate: (frm, cdt, cdn) => cost(cdt, cdn),
});
function cost(cdt, cdn) {
	const r = locals[cdt][cdn];
	frappe.model.set_value(cdt, cdn, "cost", flt(r.man_days) * flt(r.rate));
}
