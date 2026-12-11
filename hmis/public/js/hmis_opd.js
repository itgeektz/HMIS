// OPD actions shared by the OPD Desk page and the Patient Visit form.
// Each step of a visit offers only the actions that make sense for its status.
window.hmis_opd = {
	M: "hmis.api.opd.",
	actions(v) {
		const a = [];
		const fee = v.consultation_fee_status;
		if (v.status === "Booked" && v.appointment) a.push(["checkin", __("Check in")]);
		if (fee === "To Collect" && !v.consultation_invoice) a.push(["fee", __("Collect fee")]);
		if (v.consultation_invoice && fee === "Billed") a.push(["pay_fee", __("Pay fee")]);
		if (["Registered", "Awaiting Vitals"].includes(v.status)) a.push(["vitals", __("Record vitals")]);
		if (["Registered", "Awaiting Vitals", "Ready for Consultation"].includes(v.status)) a.push(["consult", __("Start consultation")]);
		if (v.status === "In Consultation" && v.encounter) a.push(["encounter", __("Open encounter")]);
		if (v.status === "Orders Pending" && !v.patient_invoice && !v.payer_invoice) a.push(["bill", __("Bill visit")]);
		if (v.patient_invoice && v.bill !== "Paid") a.push(["pay_bill", __("Collect payment")]);
		if (["In Consultation", "Orders Pending"].includes(v.status)) a.push(["close", __("Close visit")]);
		if (["Booked", "Registered", "Awaiting Vitals", "Ready for Consultation"].includes(v.status)) a.push(["cancel", __("Cancel")]);
		return a;
	},
	run(act, v, after) {
		const M = this.M;
		const done = (r) => { after && after(r && r.message); return r; };
		const call = (m, args) => frappe.call({ method: m, args, freeze: true }).then(done);
		const pay = (invoice) => frappe.prompt([
			{ fieldname: "mode_of_payment", label: __("Mode of payment"), fieldtype: "Link", options: "Mode of Payment", default: "Cash", reqd: 1 },
			{ fieldname: "reference_no", label: __("Reference (M-Pesa code, card slip)"), fieldtype: "Data" },
		], (x) => call(M + "collect_payment", Object.assign({ invoice }, x)).then(() => frappe.show_alert({ message: __("Paid"), indicator: "green" })), __("Collect payment"));
		switch (act) {
			case "checkin":
				return frappe.prompt([{ fieldname: "service_point", label: __("Service point"), fieldtype: "Link", options: "HMIS Service Point", reqd: 1 }],
					(x) => call("hmis.api.visit.check_in_appointment", { appointment: v.appointment, service_point: x.service_point }), __("Check in"));
			case "fee":
				return frappe.prompt([
					{ fieldname: "mode_of_payment", label: __("Mode of payment"), fieldtype: "Link", options: "Mode of Payment", default: "Cash", reqd: 1 },
					{ fieldname: "reference_no", label: __("Reference (M-Pesa code, card slip)"), fieldtype: "Data" },
				], (x) => call(M + "bill_consultation", Object.assign({ visit: v.name, pay: 1 }, x))
					.then(() => frappe.show_alert({ message: __("Consultation fee paid"), indicator: "green" })), __("Consultation fee"));
			case "pay_fee": return pay(v.consultation_invoice);
			case "pay_bill": return pay(v.patient_invoice);
			case "vitals":
				return frappe.new_doc("Vital Signs", { patient: v.patient, company: v.company, hmis_visit: v.name });
			case "consult":
				return frappe.call({ method: "hmis.api.visit.start_encounter", args: { visit: v.name }, freeze: true })
					.then((r) => r.message && frappe.set_route("Form", "Patient Encounter", r.message));
			case "encounter": return frappe.set_route("Form", "Patient Encounter", v.encounter);
			case "bill":
				return call(M + "bill_visit", { visit: v.name }).then((r) => {
					const m = (r && r.message) || {};
					frappe.msgprint(Object.entries(m).map(([k, n]) => `${k === "payer_invoice" ? __("Insurer") : __("Patient")}: ${frappe.utils.get_form_link("Sales Invoice", n, true)}`).join("<br>"), __("Visit bill"));
				});
			case "close":
				return frappe.confirm(__("Close this visit?"), () => call(M + "complete_visit", { visit: v.name }).then((r) => {
					const w = (r && r.message && r.message.warnings) || [];
					frappe.show_alert({ message: __("Visit closed") + (w.length ? " · " + w.join("; ") : ""), indicator: w.length ? "orange" : "green" });
				}));
			case "cancel":
				return frappe.prompt([{ fieldname: "reason", label: __("Reason"), fieldtype: "Small Text", reqd: 1 }],
					(x) => call(M + "cancel_visit", { visit: v.name, reason: x.reason }), __("Cancel visit"));
		}
	},
};
