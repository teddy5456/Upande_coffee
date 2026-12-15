// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt
//
// Stock reservation is switched on site-wide for coffee sales contracts, but
// only the coffee dashboard reserves stock. Hide ERPNext's own reservation
// buttons and "Reserve Stock" tick on every order; keep "Reserved Stock" (the
// read-only list) on contract orders only. No server calls, no doc changes.

frappe.ui.form.on("Sales Order", {
	refresh(frm) {
		const hide = () => {
			frm.remove_custom_button(__("Reserve"), __("Stock Reservation"));
			frm.remove_custom_button(__("Unreserve"), __("Stock Reservation"));
			if (!frm.doc.custom_coffee_sale) {
				frm.remove_custom_button(__("Reserved Stock"), __("Stock Reservation"));
			}
		};
		hide();
		// ERPNext draws its buttons after refresh handlers run
		setTimeout(hide, 0);
		frm.set_df_property("reserve_stock", "hidden", 1);
		if (frm.fields_dict.items && frm.fields_dict.items.grid) {
			frm.fields_dict.items.grid.update_docfield_property("reserve_stock", "hidden", 1);
		}
	},
});
