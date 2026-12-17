// Copyright (c) 2026, Upande and contributors
const WB_INTAKE = ["Coffee Internal Intake", "Coffee Outgrower Intake"];

frappe.ui.form.on("Coffee Weighbridge Allocation", {
	setup(frm) {
		frm.set_query("ticket", () => ({ filters: { status: "Valid", allocation_status: "To Allocate" } }));
		frm.set_query("sales_order", () => ({ filters: { docstatus: 1 } }));
		frm.set_query("drying_assignment", () => ({ filters: { docstatus: 0 } }));
		frm.set_query("delivery_note", () => ({ filters: { docstatus: ["<", 2] } }));
		frm.set_query("harvest_pickup", "rows", () => ({
			filters: { docstatus: 0, workflow_state: ["in", ["Draft", "Pending Weigh Approval"]] },
		}));
	},
	onload(frm) {
		const t = frappe.route_options && frappe.route_options.ticket;
		if (frm.is_new() && t && !frm.doc.ticket) frm.set_value("ticket", t);
	},
	refresh(frm) {
		toggle_rows(frm);
		if (frm.doc.docstatus === 0 && frm.doc.ticket && frm.doc.handler === "Coffee Cherry Intake") {
			frm.add_custom_button(__("Choose pickups"), () => choose_pickups(frm));
		}
		if (frm.doc.ticket) {
			frm.add_custom_button(__("Ticket"), () => frappe.set_route("Form", "Weighbridge Ticket", frm.doc.ticket), __("Open"));
		}
	},
	// a row the office adds takes the grade the weighbridge operator picked
	rows_add(frm, cdt, cdn) {
		const picked = frm.wb_picked;
		if (!picked) return;
		if (frm.doc.handler === "Coffee Drying Removal" && coffee_type_of(picked)) frappe.model.set_value(cdt, cdn, "coffee_type", coffee_type_of(picked));
		if (frm.doc.handler === "Coffee Outgrower Intake") frappe.model.set_value(cdt, cdn, "parchment_type", picked);
	},
	ticket(frm) {
		if (!frm.doc.ticket) return;
		frappe.db.get_doc("Weighbridge Ticket", frm.doc.ticket).then((t) => {
			frappe.call("upande_sensors.api.weighing_config.get_load_type", { name: t.load_type }).then((r) => {
				r.message = r.message || {};
				frm.set_value({
					load_type: t.load_type,
					net_kg: t.net_kg,
					vehicle: t.vehicle,
					party: t.party || t.party_name || "",
					handler: r.message.allocation_handler,
				});
				toggle_rows(frm);
				frm.refresh();
				if (r.message.allocation_handler === "Coffee Cherry Intake" && !(frm.doc.rows || []).length) choose_pickups(frm);
				const links = parse_links(t.links);
				const h = r.message.allocation_handler;
				frm.wb_picked = (t.item || "").startsWith("Coffee Parchment") ? t.item : "";
				// dry mill / outgrower trips: one row with the weighed kg and the bags the weighbridge operator counted
				if (WB_INTAKE.includes(h) && !(frm.doc.rows || []).length) {
					const row = frm.add_child("rows", { qty_kg: t.net_kg, bags: t.bags || 0 });
					if (h === "Coffee Internal Intake" && links.location) fill_from_bin(frm, row, links.location, t.item);
					// outgrower: the parchment type the operator picked at the bridge
					if (h === "Coffee Outgrower Intake" && t.item) frappe.model.set_value(row.doctype, row.name, "parchment_type", t.item);
					frm.refresh_field("rows");
				}
				// dry mill: the outturn lot the operator picked is the estate order
				if (h === "Coffee Internal Intake" && t.batch && !frm.doc.sales_order) {
					frappe.call("upande_coffee.weighbridge.lots.lot_order", { lot: t.batch }).then((o) => {
						if (o.message) frm.set_value("sales_order", o.message);
					});
				}
				// bin → bin: the two bins the operator picked; the type is what the source bin holds
				if (h === "Coffee Bin Transfer" && !(frm.doc.rows || []).length && links.location) {
					const row = frm.add_child("rows", { qty_kg: t.net_kg });
					fill_from_bin(frm, row, links.location, t.item);
					if (links.to_location) frm.set_value("to_warehouse", links.to_location);
					frm.refresh_field("rows");
				}
				// tables → bins: the bin the PC operator picked, the weighed kg and the coffee type the operator picked
				if (r.message.allocation_handler === "Coffee Drying Removal" && links.location && !(frm.doc.rows || []).length) {
					const row = frm.add_child("rows", { warehouse: links.location, qty_kg: t.net_kg });
					const ct = coffee_type_of(t.item);
					if (ct) row.coffee_type = ct;
					frm.refresh_field("rows");
				}
			});
		});
	},
});

// The Drying Removal row's coffee type for the parchment item the operator picked.
function coffee_type_of(item) {
	const m = /^Coffee Parchment-(.+)$/.exec(item || "");
	if (!m) return "";
	const t = m[1] === "PL" ? "P-Lite" : m[1];
	return ["P1", "P2", "P3", "P4", "P-Lite", "Honey", "Mbuni", "Naturals", "Anaerobic"].includes(t) ? t : "";
}

// The bin the coffee came out of, and its type: the grade the operator picked when the bin
// holds it, else the one type it holds (a mixed bin, or a grade it does not hold: the office picks).
function fill_from_bin(frm, row, warehouse, picked) {
	frappe.model.set_value(row.doctype, row.name, "warehouse", warehouse);
	frappe.call("upande_coffee.weighbridge.lots.bin_contents", { warehouse }).then((r) => {
		const held = r.message || [];
		if (picked && held.some((x) => x.item === picked)) {
			frappe.model.set_value(row.doctype, row.name, "parchment_type", picked);
		} else if (picked && held.length && picked.startsWith("Coffee Parchment")) {
			frappe.msgprint({ title: __("Grade not in the bin"), indicator: "orange",
				message: __("The operator picked {0}, but {1} holds {2}. Choose the type.", [picked.bold(), warehouse,
					held.map((x) => `${x.parchment_type} ${format_number(x.kg, null, 0)} kg`).join(", ")]) });
		} else if (held.length === 1) {
			frappe.model.set_value(row.doctype, row.name, "parchment_type", held[0].item);
		} else if (held.length > 1) {
			frappe.show_alert({
				message: __("{0} holds {1}: choose the type.", [warehouse,
					held.map((x) => `${x.parchment_type} ${format_number(x.kg, null, 0)} kg`).join(", ")]),
				indicator: "orange",
			}, 10);
		}
	});
}

function parse_links(value) {
	if (!value) return {};
	if (typeof value === "object") return value;
	try {
		const parsed = JSON.parse(value);
		return parsed && typeof parsed === "object" ? parsed : {};
	} catch (e) {
		return {};
	}
}

function toggle_rows(frm) {
	const h = frm.doc.handler;
	const grid = frm.fields_dict.rows.grid;
	grid.update_docfield_property("harvest_pickup", "hidden", h !== "Coffee Cherry Intake");
	grid.update_docfield_property("block", "hidden", h !== "Coffee Cherry Intake");
	grid.update_docfield_property("buckets", "hidden", h !== "Coffee Cherry Intake");
	grid.update_docfield_property("coffee_type", "hidden", h !== "Coffee Drying Removal");
	const bin_move = h === "Coffee Bin Transfer";
	grid.update_docfield_property("parchment_type", "hidden", !(WB_INTAKE.includes(h) || bin_move));
	grid.update_docfield_property("bags", "hidden", !WB_INTAKE.includes(h));
	grid.update_docfield_property("warehouse", "hidden",
		!(h === "Coffee Drying Removal" || h === "Coffee Internal Intake" || bin_move));
	frm.refresh_field("rows");
}

function choose_pickups(frm) {
	frappe.call("upande_coffee.weighbridge.handlers.candidate_pickups", { ticket: frm.doc.ticket }).then((r) => {
		const pickups = r.message || [];
		if (!pickups.length) {
			frappe.msgprint(__("No open, unweighed Harvest Pickups for the day of this ticket (or the day before)."));
			return;
		}
		const d = new frappe.ui.Dialog({
			title: __("Which pickups were on this truck? ({0} kg net)", [format_number(frm.doc.net_kg, null, 0)]),
			fields: pickups.map((p) => ({
				fieldname: p.name,
				fieldtype: "Check",
				label: `${p.name} · ${p.date} · ${p.total_buckets || 0} buckets${p.tractor ? " · " + p.tractor : ""} · ${p.workflow_state}`,
			})),
			primary_action_label: __("Split by buckets"),
			primary_action(values) {
				const chosen = Object.keys(values).filter((k) => values[k]);
				if (!chosen.length) return;
				frappe
					.call("upande_coffee.weighbridge.handlers.propose_cherry_split", { ticket: frm.doc.ticket, pickups: chosen })
					.then((s) => {
						frm.clear_table("rows");
						(s.message || []).forEach((row) => Object.assign(frm.add_child("rows"), row));
						frm.refresh_field("rows");
						d.hide();
					});
			},
		});
		d.show();
	});
}

// Tables now empty: pick from the tables of this assignment that still hold the row's coffee type.
frappe.ui.form.on("Coffee Weighbridge Allocation Row", {
	form_render(frm, cdt, cdn) {
		if (frm.doc.handler !== "Coffee Drying Removal") return;
		const field = frm.fields_dict.rows.grid.grid_rows_by_docname[cdn].grid_form.fields_dict.emptied_tables;
		if (!field || !field.$input) return;
		field.$input.off("focus.pick").on("focus.pick", () => pick_tables(frm, cdt, cdn));
	},
});

function pick_tables(frm, cdt, cdn) {
	const row = locals[cdt][cdn];
	if (!frm.doc.drying_assignment || !row.coffee_type) {
		frappe.show_alert({ message: __("Choose the drying assignment and the coffee type first."), indicator: "orange" });
		return;
	}
	frappe
		.call("upande_coffee.api.stockflowapi.tables_on", {
			assignment: frm.doc.drying_assignment,
			coffee_type: row.coffee_type,
		})
		.then((r) => {
			const tables = r.message || [];
			if (!tables.length) {
				frappe.show_alert({ message: __("No {0} left on any table.", [row.coffee_type]), indicator: "orange" });
				return;
			}
			const chosen = (row.emptied_tables || "").split(",").map((t) => t.trim());
			const d = new frappe.ui.Dialog({
				title: __("Tables now empty of {0}", [row.coffee_type]),
				fields: [
					{
						fieldname: "tables",
						fieldtype: "MultiCheck",
						label: __("Tables"),
						columns: 3,
						options: tables.map((t) => ({ label: t, value: t, checked: chosen.includes(t) })),
					},
				],
				primary_action_label: __("Set"),
				primary_action(values) {
					frappe.model.set_value(cdt, cdn, "emptied_tables", (values.tables || []).join(","));
					d.hide();
				},
			});
			d.show();
		});
}
