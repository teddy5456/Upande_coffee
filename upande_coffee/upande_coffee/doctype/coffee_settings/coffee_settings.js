// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

frappe.ui.form.on("Coffee Settings", {
	refresh(frm) {
		// Weighbridge tab = Sensor Settings → Weights & Scales (saved there on save)
		if (frm.fields_dict.load_types) {
			frappe.call("upande_sensors.api.weighbridge.get_allocation_handlers").then((r) => {
				frm.fields_dict.load_types.grid.update_docfield_property("allocation_handler", "options", [""].concat(r.message || []));
			});
		}
		const wb = __("Weighbridge");
		frm.add_custom_button(__("Weighbridge page"), () => (window.location.href = "/coffee-weighbridge"), wb);
		frm.add_custom_button(__("Tickets"), () => frappe.set_route("List", "Weighbridge Ticket"), wb);
		frm.add_custom_button(__("Open in Sensor Settings"), () => frappe.set_route("Form", "Sensor Settings"), wb);
		frm.add_custom_button(__("Send Daily Report Now"), () =>
			frappe.call({
				method: "upande_coffee.api.dailyreport.send_now",
				freeze: true,
				callback: (r) => {
					const out = r.message || {};
					frappe.msgprint(out.sent
						? __("Sent to {0}.", [out.recipients.join(", ")])
						: __("Not sent: {0}.", [out.reason]));
				},
			})
		);
	},
});

// Reset a weighbridge PC's supervisor PIN from the Scales table on this tab.
frappe.ui.form.on("Weighing Scale", {
	reset_pin(frm, cdt, cdn) {
		if (frm.doctype !== "Coffee Settings") return;
		const row = locals[cdt][cdn];
		if (frm.is_dirty() || row.__islocal) {
			frappe.msgprint(__("Save the settings first."));
			return;
		}
		const d = new frappe.ui.Dialog({
			title: __("Reset the PC PIN for {0}", [row.ticket_prefix]),
			fields: [
				{ fieldtype: "HTML", options: `<p class="text-muted">${__("The weighbridge PC takes the new supervisor PIN at its next sync (it needs the network). The old PIN stops working then.")}</p>` },
				{ fieldname: "pin", fieldtype: "Password", label: __("New PIN"), reqd: 1 },
				{ fieldname: "repeat", fieldtype: "Password", label: __("Repeat new PIN"), reqd: 1 },
			],
			primary_action_label: __("Reset PIN"),
			primary_action(v) {
				if ((v.pin || "").trim().length < 4) return frappe.msgprint(__("The PIN must have at least 4 characters."));
				if (v.pin !== v.repeat) return frappe.msgprint(__("The two PINs are not the same."));
				frappe.call({ method: "upande_sensors.api.weighing_config.reset_pc_pin", args: { scale: row.ticket_prefix, pin: v.pin }, freeze: true })
					.then(() => {
						d.hide();
						frm.reload_doc();
						frappe.show_alert({ message: __("New PIN sent. The PC takes it at its next sync."), indicator: "green" });
					});
			},
		});
		d.show();
	},
});
