frappe.ui.form.on("HMIS IP Return", {
	admission(frm) {
		if (!frm.doc.admission) return;
		hmis_ip.call("hmis.ip.medication.return_window", { admission: frm.doc.admission }, false).then((rows) => {
			frm.clear_table("items");
			(rows || []).forEach((r) => frm.add_child("items", { item_code: r.item_code, balance: r.balance, qty: r.balance }));
			frm.refresh_field("items");
		});
	},
	refresh(frm) {
		if (!frm.is_new() && frm.doc.status === "Requested" && frappe.user.has_role("HMIS Pharmacist"))
			frm.add_custom_button(__("Accept return"), () => hmis_ip.call("hmis.ip.medication.accept_return", { ret: frm.doc.name }).then(() => frm.reload_doc())).addClass("btn-primary");
	},
});
