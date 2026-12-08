frappe.ui.form.on("HMIS Discharge Summary", {
	refresh(frm) {
		if (frm.is_new()) return;
		if (frm.doc.status === "Draft") {
			frm.add_custom_button(__("Sign"), () => frappe.confirm(__("Sign the discharge summary? It cannot be changed after signing unless the discharge is reversed."),
				() => hmis_ip.call("hmis.ip.discharge.sign_summary", { summary: frm.doc.name }).then(() => frm.reload_doc()))).addClass("btn-primary");
			frm.set_intro(__("Required sections must be filled before signing. Use the refresh button on a row to pull the latest data from the record."), "blue");
		} else {
			frm.set_intro(__("Signed by {0} on {1}", [frm.doc.signed_by, frappe.datetime.str_to_user(frm.doc.signed_on)]), "green");
			frm.disable_form();
		}
		frm.add_custom_button(__("Admission"), () => frappe.set_route("Form", "HMIS Admission", frm.doc.admission));
		frm.add_custom_button(__("Patient history"), () => hmis_ip.history(frm.doc.patient));
	},
});
frappe.ui.form.on("HMIS Summary Content", {
	form_render(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		const grid = frm.fields_dict.sections.grid.grid_rows_by_docname[cdn];
		if (!grid || frm.doc.status !== "Draft" || grid.wrapper.find(".hmis-refresh").length) return;
		$(`<button class="btn btn-xs btn-default hmis-refresh" style="margin:6px 0">${__("Refresh from record")}</button>`).prependTo(grid.wrapper.find(".form-area"))
			.on("click", () => hmis_ip.call("hmis.ip.discharge.refresh_section", { summary: frm.doc.name, idx: row.idx }).then(() => frm.reload_doc()));
	},
});
