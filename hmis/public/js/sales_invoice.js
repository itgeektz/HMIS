frappe.ui.form.on("Sales Invoice", {
	refresh(frm) {
		if (frm.doc.hmis_payer_role) {
			const color = frm.doc.hmis_payer_role === "Payer" ? "blue" : "gray";
			frm.dashboard.set_headline_alert(
				`<span class="indicator-pill ${color}">${__("Bill to")}: ${frappe.utils.escape_html(frm.doc.hmis_payer_role)}</span>` +
				(frm.doc.hmis_payer_plan ? ` ${frappe.utils.escape_html(frm.doc.hmis_payer_plan)}` : "")
			);
		}
	},
	hmis_patient_policy(frm) {
		if (frm.doc.hmis_patient_policy) frm.set_value("hmis_payer_role", "Payer");
	},
});
