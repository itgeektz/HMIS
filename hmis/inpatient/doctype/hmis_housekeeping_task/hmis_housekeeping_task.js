frappe.ui.form.on("HMIS Housekeeping Task", {
	refresh(frm) {
		const go = (a) => hmis_ip.call("hmis.ip.beds.housekeeping", { task: frm.doc.name, action: a }).then(() => frm.reload_doc());
		if (frm.doc.status === "Open") frm.add_custom_button(__("Start cleaning"), () => go("start")).addClass("btn-primary");
		if (frm.doc.status !== "Done") frm.add_custom_button(__("Bed ready"), () => go("done"));
	},
});
