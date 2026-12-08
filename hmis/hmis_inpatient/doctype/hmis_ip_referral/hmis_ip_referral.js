frappe.ui.form.on("HMIS IP Referral", {
	refresh(frm) {
		if (frm.is_new() || !["Open", "Seen", "Co-managing"].includes(frm.doc.status)) return;
		if (frm.doc.status === "Open") frm.add_custom_button(__("Respond"), () => frappe.prompt([
			{ fieldname: "response", fieldtype: "Small Text", label: __("Opinion / recommendations"), reqd: 1 },
			{ fieldname: "co_manage", fieldtype: "Check", label: __("Co-manage this patient") },
		], (v) => hmis_ip.call("hmis.ip.clinical.respond_referral", Object.assign({ referral: frm.doc.name }, v)).then(() => frm.reload_doc()), __("Respond"))).addClass("btn-primary");
		frm.add_custom_button(__("Close"), () => hmis_ip.call("hmis.ip.clinical.close_referral", { referral: frm.doc.name }).then(() => frm.reload_doc()));
	},
});
