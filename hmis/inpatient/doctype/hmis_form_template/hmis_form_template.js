frappe.ui.form.on("HMIS Form Template", {
	refresh(frm) {
		if (!frm.is_new()) frm.add_custom_button(__("Preview"), () => hmis_ip.fill_form(frm.doc.name, { patient: null }));
		frm.set_intro(__("Design the form here. Select options take 'Label|score'. Score bands turn the total into a risk band and can alert the consultant. Attach the form to screens in 'Where it is used'."), "blue");
	},
});
