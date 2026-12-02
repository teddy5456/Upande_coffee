// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.ui.form.on("Seedling Dispatch", {
	setup(frm) {
		frm.set_query("reservation", () => ({
			filters: {
				status: ["in", ["Reserved", "Partly Dispatched"]],
				...(frm.doc.purpose ? { purpose: frm.doc.purpose } : {}),
			},
		}));
		frm.set_query("lot", "items", () => ({
			query: "upande_coffee.coffee_production.nursery.lots_with_stock",
			filters: frm.__res_variety ? { variety: frm.__res_variety } : {},
		}));
	},
	refresh(frm) {
		frm.trigger("reservation");
	},
	reservation(frm) {
		frm.__res_variety = null;
		if (!frm.doc.reservation) return;
		frappe.db.get_value("Seedling Reservation", frm.doc.reservation, ["purpose", "variety", "balance_qty"]).then((r) => {
			const m = r.message || {};
			frm.__res_variety = m.variety || null;
			if (m.purpose && frm.doc.docstatus === 0 && frm.doc.purpose !== m.purpose) frm.set_value("purpose", m.purpose);
			if (frm.doc.docstatus === 0) frm.set_intro(__("Reservation still to dispatch: {0} seedlings", [m.balance_qty]), "blue");
		});
	},
});
frappe.ui.form.on("Seedling Dispatch Item", {
	lot(frm, cdt, cdn) {
		const r = locals[cdt][cdn];
		if (!r.lot) return;
		frappe.call("upande_coffee.coffee_production.nursery.lot_available", { lot: r.lot }).then((x) => frappe.model.set_value(cdt, cdn, "available", x.message));
	},
	qty: (frm) => frm.set_value("total_qty", (frm.doc.items || []).reduce((s, r) => s + cint(r.qty), 0)),
});
