frappe.ui.form.on("HMIS Transfer Request", {
	setup(frm) { frm.set_query("to_bed", () => ({ filters: { is_group: 0, hmis_bed_status: "Vacant Clean" } })); },
	refresh(frm) {
		if (!frm.is_new() && frm.doc.status === "Requested") {
			frm.add_custom_button(__("Accept and move"), () => hmis_ip.call("hmis.ip.admission.accept_transfer", { request: frm.doc.name }).then(() => frm.reload_doc())).addClass("btn-primary");
			frm.add_custom_button(__("Reject"), () => frappe.db.set_value(frm.doctype, frm.doc.name, "status", "Rejected").then(() => frm.reload_doc()));
		}
	},
});
