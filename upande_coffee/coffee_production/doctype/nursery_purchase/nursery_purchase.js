// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.ui.form.on("Nursery Purchase Item", {
	qty: (frm, cdt, cdn) => amount(frm, cdt, cdn),
	rate: (frm, cdt, cdn) => amount(frm, cdt, cdn),
	items_remove: (frm) => total(frm),
});
function amount(frm, cdt, cdn) {
	const r = locals[cdt][cdn];
	frappe.model.set_value(cdt, cdn, "amount", flt(r.qty) * flt(r.rate));
	total(frm);
}
function total(frm) {
	frm.set_value("total", (frm.doc.items || []).reduce((s, r) => s + flt(r.amount), 0));
}
