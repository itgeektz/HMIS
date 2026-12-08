frappe.ui.form.on("HMIS Gate Pass", {
	refresh(frm) {
		if (frm.doc.status === "Issued") frm.add_custom_button(__("Patient left (scan)"), () =>
			hmis_ip.call("hmis.ip.discharge.scan_gate_pass", { gate_pass: frm.doc.name }).then(() => frm.reload_doc())).addClass("btn-primary");
	},
});
