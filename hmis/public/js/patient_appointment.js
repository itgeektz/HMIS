frappe.ui.form.on("Patient Appointment", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.status === "Cancelled") return;
		if (frm.doc.hmis_visit) {
			frm.add_custom_button(__("Patient Visit"), () => frappe.set_route("Form", "Patient Visit", frm.doc.hmis_visit), __("HMIS"));
		}
		if (!frm.doc.hmis_queue_token && frm.doc.appointment_date === frappe.datetime.get_today()) {
			frm.add_custom_button(__("Check In (token + registration)"), () => {
				frappe.prompt(
					[{ fieldname: "service_point", fieldtype: "Link", options: "HMIS Service Point", label: __("Service Point"), reqd: 1,
						get_query: () => ({ filters: { company: frm.doc.company, enabled: 1 } }) }],
					(v) => frappe.call("hmis.api.visit.check_in_appointment", { appointment: frm.doc.name, service_point: v.service_point })
						.then((r) => { frappe.show_alert({ message: __("Checked in"), indicator: "green" }); frm.reload_doc(); return r; }),
					__("Check In")
				);
			}, __("HMIS"));
		}
	},
});
