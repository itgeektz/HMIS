frappe.ui.form.on("HMIS Share Payout", {
	onload(frm) {
		if (frm.is_new() && frm.doc.company) {
			frappe.call({ method: "hmis.share.payout.prepare", args: { company: frm.doc.company, period_to: frm.doc.period_to }, freeze: true }).then((r) => frappe.set_route("Form", "HMIS Share Payout", r.message));
		}
	},
	refresh(frm) {
		if (frm.is_new()) return;
		const call = (m) => frappe.call({ method: `hmis.share.payout.${m}`, args: { payout: frm.doc.name }, freeze: true }).then(() => frm.reload_doc());
		if (frm.doc.status === "Draft") frm.add_custom_button(__("Approve"), () => call("approve")).addClass("btn-primary");
		if (frm.doc.status === "Approved") frm.add_custom_button(__("Post to payroll / supplier"), () => frappe.confirm(__("Create the payroll and supplier documents and mark the lines paid?"), () => call("post"))).addClass("btn-primary");
		frm.add_custom_button(__("Statements"), () => frappe.utils.print(frm.doctype, frm.doc.name, "HMIS Share Statement"));
		frm.set_intro(__("Net = payable − recoveries (capped) − collection fee − tax − retention. Held doctors are listed but not paid."), "blue");
	},
});
