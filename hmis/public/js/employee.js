frappe.ui.form.on("Employee", {
	refresh(frm) {
		if (frm.is_new() || !frm.doc.hmis_staff_type) return;
		const today = frappe.datetime.get_today();
		const bad = (frm.doc.hmis_credentials || []).filter((c) => c.valid_till && c.valid_till < today);
		if (bad.length) {
			frm.dashboard.set_headline_alert(`<span class="indicator-pill red">${__("Expired credentials")}: ${bad.map((c) => frappe.utils.escape_html(c.credential_type)).join(", ")}</span>`);
		}
		if (frm.doc.hmis_practitioner) {
			frm.add_custom_button(__("Practitioner"), () => frappe.set_route("Form", "Healthcare Practitioner", frm.doc.hmis_practitioner), __("HMIS"));
		}
		frm.add_custom_button(__("Fee Share Entries"), () => frappe.set_route("List", "HMIS Fee Share Entry", { employee: frm.doc.name }), __("HMIS"));
	},
});
