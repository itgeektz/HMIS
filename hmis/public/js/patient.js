frappe.ui.form.on("Patient", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Patient EMR"), () => frappe.set_route("hmis-patient-emr", frm.doc.name), __("HMIS"));
		frm.add_custom_button(__("Add Policy"), () => frappe.new_doc("HMIS Patient Policy", { patient: frm.doc.name }), __("HMIS"));
		frm.add_custom_button(__("Open Visit"), () => frappe.new_doc("Patient Visit", { patient: frm.doc.name }), __("HMIS"));
		if (frm.doc.hmis_restricted) {
			frm.dashboard.set_headline_alert(`<span class="indicator-pill red">${__("Restricted records")}</span>`);
		}
	},
});
