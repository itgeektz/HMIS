// HMIS: live NEWS2 and abnormal-flag preview while the nurse records vitals.
(() => {
	const TRIGGERS = ["temperature", "pulse", "respiratory_rate", "bp_systolic", "bp_diastolic", "hmis_spo2", "hmis_on_oxygen", "hmis_consciousness", "hmis_blood_glucose", "patient"];
	const RISK_COLOR = { Low: "green", "Low-Medium": "yellow", Medium: "orange", High: "red" };

	const preview = frappe.utils.debounce((frm) => {
		if (!frm.doc.patient || frm.doc.docstatus !== 0) return;
		frappe.call({ method: "hmis.api.vitals.preview", args: { doc: frm.doc } }).then((r) => {
			const m = r.message || {};
			frm.dashboard.clear_headline();
			const parts = [];
			if (m.news2) {
				parts.push(`<span class="indicator-pill ${RISK_COLOR[m.news2.risk] || "gray"}">NEWS2 ${m.news2.score} · ${frappe.utils.escape_html(m.news2.risk)}</span> ${frappe.utils.escape_html(m.news2.response)}${m.news2.complete ? "" : " <i>(incomplete set)</i>"}`);
			}
			(m.flags || []).forEach((f) => {
				const color = f.level.startsWith("Critical") ? "red" : "orange";
				parts.push(`<span class="indicator-pill ${color}">${frappe.utils.escape_html(f.parameter)} ${f.value} ${frappe.utils.escape_html(f.level)}</span>`);
			});
			if (parts.length) frm.dashboard.set_headline_alert(parts.join(" "));
		});
	}, 500);

	const handlers = {
		refresh(frm) {
			if (frm.doc.patient) frm.add_custom_button(__("Patient EMR"), () => frappe.set_route("hmis-patient-emr", frm.doc.patient));
			preview(frm);
		},
	};
	TRIGGERS.forEach((f) => (handlers[f] = (frm) => preview(frm)));
	frappe.ui.form.on("Vital Signs", handlers);
})();
