// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.ui.form.on("Nursery Daily Check", {
	setup(frm) {
		frm.set_query("lot", "beds", () => ({ filters: { closed: 0 } }));
	},
	refresh(frm) {
		if (frm.doc.docstatus === 0) {
			frm.add_custom_button(__("Load beds"), () => {
				frappe.call({
					method: "upande_coffee.coffee_production.nursery.daily_check_rows",
					args: { section: frm.doc.section || null },
					freeze: true,
					callback(r) {
						frm.clear_table("beds");
						(r.message || []).forEach((row) => Object.assign(frm.add_child("beds"), row));
						frm.refresh_field("beds");
						frappe.show_alert({ message: __("{0} rows loaded", [(r.message || []).length]), indicator: "green" });
					},
				});
			});
		}
	},
});
