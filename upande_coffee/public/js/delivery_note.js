// Copyright (c) 2026, Upande and contributors
// For license information, please see license.txt
//
// Delivery Note coffee behaviour — see coffee_selling.js. Gated on the
// Business Unit name containing "endebess"; other business units unaffected.
//
//  - "Get Items From → Outturn Statement" opens the grade picker: choose an
//    outturn, tick grades, adjust bags/pockets — rows append with batches
//  - Bags + pockets drive qty (bags x bag weight + pockets kg), capped at
//    what remains of that grade on the outturn
//  - Dispatch approval (Mill Manager → General Manager → Director): ask,
//    approve or send back from the form; the rules live in
//    upande_coffee/dispatch_approval.py

frappe.ui.form.on("Delivery Note", {
	refresh(frm) {
		upande_coffee.selling.setup_outturn_query(frm);
		if (upande_coffee.selling.is_coffee(frm) && frm.doc.docstatus === 0) {
			frm.add_custom_button(
				__("Outturn Statement"),
				() => upande_coffee.selling.open_outturn_picker(frm),
				__("Get Items From")
			);
		}
		upande_coffee_dispatch_approval(frm);
	},

	business_unit(frm) {
		upande_coffee.selling.setup_outturn_query(frm);
		frm.refresh();
	},

	custom_business_unit(frm) {
		upande_coffee.selling.setup_outturn_query(frm);
		frm.refresh();
	},
});

frappe.ui.form.on("Delivery Note Item", {
	custom_outturn_number(frm, cdt, cdn) {
		upande_coffee.selling.prefill_row(frm, cdt, cdn);
	},
	custom_no_of_bags(frm, cdt, cdn) {
		upande_coffee.selling.calc_qty(frm, cdt, cdn);
	},
	custom_no_of_pockets(frm, cdt, cdn) {
		upande_coffee.selling.calc_qty(frm, cdt, cdn);
	},
});

const AP_API = "upande_coffee.api.dispatchapi.";

function upande_coffee_dispatch_approval(frm) {
	if (frm.is_new() || frm.doc.docstatus !== 0) return;
	frappe.call({ method: AP_API + "approval_info", args: { name: frm.doc.name } }).then((r) => {
		const ap = r.message;
		if (!ap || !(ap.required || ap.state)) return;
		const st = ap.state || "";
		const color = st === "Approved" ? "green" : st === "Sent Back" ? "red" : "orange";
		const said = st === "Approved"
			? __("Approved by the {0}: submit when the truck leaves.", [ap.steps.join(", ")])
			: st === "Sent Back" ? __("Sent back: fix it, then ask for approval again.")
			: st ? __("Waiting on the {0}.", [ap.waiting_on])
			: __("Needs approval by the {0} before the truck leaves.", [ap.steps.join(", ")]);
		frm.set_intro(said, color);
		const done = (method, args, msg) => frappe.call({ method: AP_API + method, args, freeze: true }).then(() => {
			frappe.show_alert({ message: msg, indicator: "green" });
			frm.reload_doc();
		});
		if (ap.can_request) {
			frm.add_custom_button(__("Ask for approval"), () => {
				const go = () => done("request_approval", { name: frm.doc.name }, __("The Mill Manager is asked to approve."));
				frm.is_dirty() ? frm.save().then(go) : go();
			}).addClass("btn-primary");
		}
		if (ap.can_approve) {
			frm.add_custom_button(__("Approve as {0}", [ap.waiting_on]), () =>
				frappe.confirm(__("Approve {0}? The next approver is emailed at once.", [frm.doc.name]), () =>
					done("approve_note", { name: frm.doc.name }, __("Approved."))), __("Approval"));
		}
		if (ap.can_approve || (st === "Approved" && frappe.user.has_role(ap.roles || []))) {
			frm.add_custom_button(__("Send back"), () =>
				frappe.prompt({ fieldname: "reason", fieldtype: "Small Text", label: __("Why does it go back?"), reqd: 1 },
					(v) => done("send_back_note", { name: frm.doc.name, reason: v.reason }, __("Sent back to its maker.")),
					__("Send back {0}", [frm.doc.name]), __("Send back")), __("Approval"));
		}
	});
}
