frappe.ui.form.on("HMIS Emergency Registration", {
	unknown_patient(frm) { frm.set_df_property("first_name", "reqd", !frm.doc.unknown_patient); },
	refresh(frm) {
		frm.set_df_property("first_name", "reqd", !frm.doc.unknown_patient);
		if (frm.is_new()) {
			frm.set_intro(__("Minimal details only. Tick Unidentified for an unknown or accident patient: a temporary name is given and the patient is identified later. Orders are released without a money check for the emergency window."), "blue");
			return;
		}
		if (frm.doc.visit) frm.add_custom_button(__("Open visit"), () => frappe.set_route("Form", "Patient Visit", frm.doc.visit));
		if (frm.doc.patient && !frm.doc.identified && frm.doc.unknown_patient) {
			frm.add_custom_button(__("Identify patient"), () => frappe.prompt([
				{ fieldname: "first_name", fieldtype: "Data", label: __("First name"), reqd: 1 },
				{ fieldname: "last_name", fieldtype: "Data", label: __("Last name") },
				{ fieldname: "dob", fieldtype: "Date", label: __("Date of birth") },
				{ fieldname: "mobile", fieldtype: "Data", label: __("Mobile") },
				{ fieldname: "id_type", fieldtype: "Select", label: __("ID type"), options: "\nNational ID\nPassport\nBirth Certificate\nAlien ID\nRefugee ID" },
				{ fieldname: "id_number", fieldtype: "Data", label: __("ID number") },
			], (v) => hmis_ip.call("hmis.ip.admission.identify_patient", Object.assign({ registration: frm.doc.name }, v)).then(() => frm.reload_doc()), __("Identify")),
			).addClass("btn-primary");
		}
		if (frm.doc.patient) frm.add_custom_button(__("Admit"), () => frappe.prompt([
			{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason for admission"), reqd: 1 },
			{ fieldname: "visit_type", fieldtype: "Select", label: __("Type"), options: "IP\nER Observation\nDaycare", default: "IP" },
			{ fieldname: "consultant", fieldtype: "Link", options: "Healthcare Practitioner", label: __("Consultant") },
		], (v) => hmis_ip.call("hmis.ip.admission.request_admission", Object.assign({ patient: frm.doc.patient, visit: frm.doc.visit, company: frm.doc.company, admission_type: "Emergency" }, v))
			.then((a) => frappe.set_route("Form", "HMIS Admission", a)), __("Admit")));
	},
});
