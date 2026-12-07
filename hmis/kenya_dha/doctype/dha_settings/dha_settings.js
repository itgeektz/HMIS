frappe.ui.form.on("DHA Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Control centre"), () => frappe.set_route("dha-control-centre"));
		frm.add_custom_button(__("Mapping workbench"), () => frappe.set_route("terminology-workbench"));
		if (frm.doc.environment === "Mock") frm.set_intro(__("Mock mode: DHA is simulated locally. OTP 123456 is valid. Switch to UAT after adding credentials."), "blue");
		else if (frm.doc.environment === "Production") frm.set_intro(__("Production: real patients, real claims."), "red");
	},
});
