// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.ui.form.on("Seedling Reservation", {
	refresh(frm) {
		if (frm.is_new() || ["Fulfilled", "Cancelled"].includes(frm.doc.status)) return;
		frm.add_custom_button(__("Dispatch seedlings"), () => {
			frappe.new_doc("Seedling Dispatch", {
				purpose: frm.doc.purpose,
				reservation: frm.doc.name,
				recipient: frm.doc.recipient,
				destination_block: frm.doc.destination_block,
			});
		}, __("Create"));
		if (frm.doc.over_target) {
			frm.dashboard.set_headline_alert(__("{0} reservations are above the allocation target.", [frm.doc.purpose]), "orange");
		}
	},
	qty: (frm) => frm.set_value("amount", flt(frm.doc.qty) * flt(frm.doc.price_per_seedling)),
	price_per_seedling: (frm) => frm.set_value("amount", flt(frm.doc.qty) * flt(frm.doc.price_per_seedling)),
});
