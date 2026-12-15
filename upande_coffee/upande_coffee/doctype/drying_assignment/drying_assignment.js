frappe.ui.form.on("Drying Assignment", {
	setup(frm) {
		// Cancel the assignment first; its weighbridge allocations are cancelled after it.
		frm.ignore_doctypes_on_cancel_all = ["Coffee Weighbridge Allocation"];
	},
});
