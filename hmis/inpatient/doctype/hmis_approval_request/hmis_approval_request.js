frappe.ui.form.on("HMIS Approval Request", {
	refresh(frm) {
		if (frm.doc.status !== "Pending") return;
		const approvers = (frm.doc.approvers || "").split("\n");
		const me = frappe.session.user;
		if (approvers.includes(me) && me !== frm.doc.requested_by) {
			const go = (approve) => frappe.prompt([
				{ fieldname: "otp", fieldtype: "Data", label: __("Code from SMS / email"), description: __("Leave empty if codes are switched off") },
				{ fieldname: "note", fieldtype: "Small Text", label: __("Note"), reqd: approve ? 0 : 1 },
			], (v) => hmis_ip.call("hmis.ip.billing.decide", { request: frm.doc.name, approve: approve ? 1 : 0, otp: v.otp, note: v.note }).then(() => frm.reload_doc()),
			approve ? __("Approve") : __("Reject"));
			frm.add_custom_button(__("Approve"), () => go(true)).addClass("btn-primary");
			frm.add_custom_button(__("Reject"), () => go(false));
		}
		if (approvers.includes(me) || me === frm.doc.requested_by) frm.add_custom_button(__("Resend code"), () => hmis_ip.call("hmis.ip.billing.resend_code", { request: frm.doc.name }));
		frm.set_intro(__("Waiting for: {0}", [approvers.join(", ")]), "orange");
	},
});
