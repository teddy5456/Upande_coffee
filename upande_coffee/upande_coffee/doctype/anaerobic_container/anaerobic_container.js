// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt

// Cherry goes into a container from the wet mill (a day's batch). When the
// container is emptied onto the tables, a Drying Assignment with route
// Anaerobic takes it out of here.
frappe.ui.form.on("Anaerobic Container", {
	refresh(frm) {
		if (frm.is_new() || !frm.doc.active) return;
		frm.add_custom_button(__("Fill from wet mill"), () => {
			const d = new frappe.ui.Dialog({
				title: __("Fill {0} from the wet mill", [frm.doc.name]),
				fields: [
					{ fieldname: "batch", fieldtype: "Link", options: "Batch", label: __("Harvest day (cherry batch)"), reqd: 1,
						get_query: () => ({ filters: { batch_id: ["like", "CHERRY-%"] } }) },
					{ fieldname: "kg", fieldtype: "Float", label: __("Cherry kg"), reqd: 1 },
					{ fieldname: "posting_date", fieldtype: "Date", label: __("Date"), default: frappe.datetime.get_today(), reqd: 1 },
				],
				primary_action_label: __("Fill"),
				primary_action(v) {
					frappe.call({ method: "upande_coffee.post_harvest.anaerobic.fill", args: { container: frm.doc.name, ...v }, freeze: true })
						.then(() => { d.hide(); frm.reload_doc(); });
				},
			});
			d.show();
		});
		if (frm.doc.cherry_kg > 0) {
			frm.add_custom_button(__("Empty onto the tables"), () => {
				frappe.new_doc("Drying Assignment", { batch: frm.doc.current_batch }).then(() => {
					const f = cur_frm;
					const row = f.add_child("table_assignments", { route: "Anaerobic", coffee_type: "Anaerobic", anaerobic_container: frm.doc.name });
					f.refresh_field("table_assignments");
				});
			});
		}
	},
});
