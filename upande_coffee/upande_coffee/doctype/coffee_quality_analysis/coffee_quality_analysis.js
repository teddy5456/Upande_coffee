// Copyright (c) 2026, Upande and contributors
// Final Quality Analysis Report: each option picker only offers its own list;
// each CBK class shows what it means from the Cupping Marks guide.
const CQA_LISTS = {
	crop_type: "Crop Type", size: "Size", colour: "Colour", roast_type: "Roast Type", centre_cut: "Centre Cut",
	acidity: "Acidity", body: "Body", cup_quality_label: "Cup Quality Label",
	green_defects: "Green Defect", roast_defects: "Roast Defect", taints: "Taint", flavour_aroma: "Flavour Aroma",
};
const CQA_CLASSES = ["green_quality", "roast_quality", "cup_quality"];

function cqa_hint(frm, f) {
	const g = frm._cqa_guide;
	if (!g) return;
	const v = (frm.doc[f] || "").trim();
	const b = g.bands.find((x) => x.cbk_class === v);
	frm.set_df_property(f, "description", v ? (b ? `${v} → ${b.quality} · ${b.cup_description}` : __("Not a CBK class in the guide")) : __("Classes: {0}", [g.classes.join(", ")]));
}

frappe.ui.form.on("Coffee Quality Analysis", {
	setup(frm) {
		frm.set_query("outturn_statement", () => ({ filters: { docstatus: 1, outturn_type: "Normal" } }));
		Object.entries(CQA_LISTS).forEach(([f, lst]) => {
			const q = () => ({ filters: { option_list: lst, disabled: 0 } });
			if (["green_defects", "roast_defects", "taints", "flavour_aroma"].includes(f)) frm.set_query("option", f, q);
			else frm.set_query(f, q);
		});
	},
	onload(frm) {
		frappe.call("upande_coffee.api.cuppingapi.get_guide").then((r) => {
			frm._cqa_guide = r.message;
			CQA_CLASSES.forEach((f) => cqa_hint(frm, f));
		});
	},
	green_quality: (frm) => cqa_hint(frm, "green_quality"),
	roast_quality: (frm) => cqa_hint(frm, "roast_quality"),
	cup_quality: (frm) => cqa_hint(frm, "cup_quality"),
});

frappe.ui.form.on("Coffee Quality Analysis Grade", {
	cbk_class(frm, cdt, cdn) {
		const row = locals[cdt][cdn], g = frm._cqa_guide;
		if (!g) return;
		const b = g.bands.find((x) => x.cbk_class === (row.cbk_class || "").trim());
		frappe.model.set_value(cdt, cdn, "meaning", b ? `${b.quality} · ${b.cup_description}` : "");
	},
});
