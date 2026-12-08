frappe.ui.form.on("HMIS IP Medication Order", {
	refresh(frm) {
		if (frm.is_new()) return;
		const go = (action, reason) => hmis_ip.call("hmis.ip.medication.change_order", { order: frm.doc.name, action, reason }).then(() => frm.reload_doc());
		const ask = (action) => frappe.prompt([{ fieldname: "reason", fieldtype: "Data", label: __("Reason"), reqd: 1 }], (v) => go(action, v.reason));
		if (frm.doc.status === "Active") { frm.add_custom_button(__("Hold"), () => ask("hold")); frm.add_custom_button(__("Stop"), () => ask("stop")); }
		if (frm.doc.status === "Held") frm.add_custom_button(__("Resume"), () => go("resume"));
		if (frm.doc.verbal_order && !frm.doc.verbal_signed_on) {
			frm.set_intro(__("Verbal order: the doctor must sign it"), "orange");
			frm.add_custom_button(__("Sign verbal order"), () => hmis_ip.call("hmis.ip.medication.sign_verbal_order", { order: frm.doc.name }).then(() => frm.reload_doc()));
		}
		if (frm.doc.high_alert || frm.doc.controlled) frm.dashboard.add_indicator(__("Second nurse check at every dose"), "red");
	},
});
