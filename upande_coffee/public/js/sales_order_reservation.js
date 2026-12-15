// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt
//
// Stock reservation is switched on site-wide for coffee sales contracts, but
// only the coffee dashboard reserves stock. Hide ERPNext's own reservation
// buttons and "Reserve Stock" tick on every order; keep "Reserved Stock" (the
// read-only list) on contract orders only, and hide Create > Delivery Note on
// submitted contract orders (Load truck makes their notes). No server calls, no doc changes.

frappe.ui.form.on("Sales Order", {
	refresh(frm) {
		const hide = () => {
			frm.remove_custom_button(__("Reserve"), __("Stock Reservation"));
			frm.remove_custom_button(__("Unreserve"), __("Stock Reservation"));
			if (!frm.doc.custom_coffee_sale) {
				frm.remove_custom_button(__("Reserved Stock"), __("Stock Reservation"));
			} else if (frm.doc.docstatus === 1) {
				// contract trucks are loaded from the coffee dashboard (Load truck) so each line keeps its lot
				frm.remove_custom_button(__("Delivery Note"), __("Create"));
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
