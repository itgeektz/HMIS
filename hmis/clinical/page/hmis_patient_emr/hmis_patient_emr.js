// Doctor's single view: patient summary, allergies, active problems (ICD-11), current visit,
// vitals trend, encounter timeline with orders, lab results. Every row is access-checked server-side.
frappe.pages["hmis-patient-emr"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Patient EMR"), single_column: true });
	const esc = (s) => frappe.utils.escape_html(String(s ?? ""));
	const $body = $(`<div class="hmis-emr" style="padding:12px 0"></div>`).appendTo(page.main);

	$(`<style>
		.hmis-emr .card-box{border:1px solid var(--border-color);border-radius:8px;padding:12px 14px;margin-bottom:12px;background:var(--card-bg)}
		.hmis-emr h5{margin:0 0 8px;font-weight:600}
		.hmis-emr .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px}
		.hmis-emr .tl-item{border-left:3px solid var(--primary);padding:4px 0 10px 12px;margin-left:4px}
		.hmis-emr .muted{color:var(--text-muted)}
		.hmis-emr table{width:100%}
		.hmis-emr td,.hmis-emr th{padding:3px 6px;font-size:12px;border-bottom:1px solid var(--border-color)}
	</style>`).appendTo(page.main);

	const patient_field = page.add_field({
		fieldname: "patient", label: __("Patient"), fieldtype: "Link", options: "Patient",
		change() { const p = patient_field.get_value(); if (p && p !== page.__patient) load(p); },
	});
	page.set_secondary_action(__("Refresh"), () => page.__patient && load(page.__patient));

	function vitals_chart(el, vitals) {
		const rows = vitals.slice().reverse().filter((v) => v.signs_date);
		if (rows.length < 2 || !frappe.Chart) return;
		const num = (x) => { const n = parseFloat(String(x ?? "").replace(/[^\d.-]/g, "")); return isNaN(n) ? null : n; };
		new frappe.Chart(el, {
			type: "line", height: 220,
			data: {
				labels: rows.map((v) => frappe.datetime.str_to_user(v.signs_date)),
				datasets: [
					{ name: __("Pulse"), values: rows.map((v) => num(v.pulse) || 0) },
					{ name: __("Systolic"), values: rows.map((v) => num(v.bp_systolic) || 0) },
					{ name: __("Resp. rate"), values: rows.map((v) => num(v.respiratory_rate) || 0) },
					{ name: __("NEWS2"), values: rows.map((v) => num(v.hmis_news2_score) || 0) },
				],
			},
			lineOptions: { regionFill: 0, dotSize: 3 },
		});
	}

	function render(d) {
		const p = d.patient;
		const allergies = (p.allergies || []).map((a) => `<span class="indicator-pill red">${esc(a.allergen)}${a.severity ? " · " + esc(a.severity) : ""}</span>`).join(" ")
			|| (p.allergy_text ? esc(p.allergy_text) : `<span class="muted">${__("No known allergies recorded")}</span>`);
		const problems = (d.problems || []).map((x) => `<div><b>${esc(x.icd11_code)}</b> ${esc(x.diagnosis_title)} <span class="muted">${esc(x.diagnosis_type)}</span></div>`).join("")
			|| `<span class="muted">${__("None coded")}</span>`;
		const cv = d.current_visit;
		const current = cv
			? `<div><b>${esc(cv.name)}</b> · ${esc(cv.status)} · ${esc(cv.medical_department || "")}</div>
			   <div>${__("Payer")}: ${esc(cv.payer_type)} ${esc(cv.payer_plan || "")}</div>
			   ${cv.news2_score != null ? `<div>NEWS2: <b>${esc(cv.news2_score)}</b> ${esc(cv.news2_risk || "")}</div>` : ""}
			   <div style="margin-top:6px"><a href="/app/patient-visit/${encodeURIComponent(cv.name)}">${__("Open visit")}</a></div>`
			: `<span class="muted">${__("No open visit")}</span>`;
		const hidden_total = Object.values(d.hidden || {}).reduce((a, b) => a + b, 0);
		const hidden = hidden_total
			? `<div class="alert alert-warning">${__("{0} record(s) are outside your access (no care relationship or restricted).", [hidden_total])}
				<button class="btn btn-xs btn-danger hmis-bg" style="margin-left:8px">${__("Emergency access")}</button>
				<button class="btn btn-xs btn-default hmis-req" style="margin-left:4px">${__("Request access")}</button></div>`
			: "";

		const encounters = (d.encounters || []).map((e) => {
			const dx = (e.diagnoses || []).map((x) => `${x.is_primary ? "★ " : ""}<b>${esc(x.icd11_code)}</b> ${esc(x.diagnosis_title)}`).join("; ");
			const drugs = (e.drugs || []).map((x) => `${esc(x.drug_name || x.drug_code || x.medication)} ${esc(x.dosage || "")} ${esc(x.period || "")}`).join(", ");
			const labs = (e.labs || []).map((x) => esc(x.lab_test_name || x.lab_test_code)).join(", ");
			const procs = (e.procedures || []).map((x) => esc(x.procedure_name || x.procedure)).join(", ");
			return `<div class="tl-item">
				<div><b>${frappe.datetime.str_to_user(e.encounter_date)}</b> · ${esc(e.practitioner_name || e.practitioner || "")} · ${esc(e.medical_department || "")}
					<a class="muted" href="/app/patient-encounter/${encodeURIComponent(e.name)}">${esc(e.name)}</a></div>
				${dx ? `<div>${__("Dx")}: ${dx}</div>` : ""}
				${drugs ? `<div>${__("Rx")}: ${drugs}</div>` : ""}
				${labs ? `<div>${__("Lab")}: ${labs}</div>` : ""}
				${procs ? `<div>${__("Procedures")}: ${procs}</div>` : ""}
				${e.encounter_comment ? `<div class="muted">${esc(e.encounter_comment)}</div>` : ""}
			</div>`;
		}).join("") || `<span class="muted">${__("No encounters")}</span>`;

		const labs = (d.lab_tests || []).map((t) => {
			const res = (t.results || []).map((r) => `<tr><td>${esc(r.lab_test_name || r.lab_test_event)}</td><td><b>${esc(r.result_value)}</b> ${esc(r.lab_test_uom || "")}</td><td class="muted">${esc(r.normal_range || "")}</td></tr>`).join("");
			return `<div style="margin-bottom:8px"><b>${esc(t.lab_test_name || t.template)}</b> <span class="muted">${esc(t.result_date || "")} · ${esc(t.status || "")}</span>
				${res ? `<table>${res}</table>` : ""}</div>`;
		}).join("") || `<span class="muted">${__("No lab tests")}</span>`;

		const last_v = (d.vitals || [])[0];
		const vit = last_v
			? `<div>T ${esc(last_v.temperature || "-")} · P ${esc(last_v.pulse || "-")} · RR ${esc(last_v.respiratory_rate || "-")} · BP ${esc(last_v.bp_systolic || "-")}/${esc(last_v.bp_diastolic || "-")} · SpO2 ${esc(last_v.hmis_spo2 || "-")} · BMI ${esc(last_v.bmi || "-")}</div>
			   <div class="muted">${frappe.datetime.str_to_user(last_v.signs_date)} ${esc(last_v.signs_time || "")}</div>`
			: `<span class="muted">${__("No vitals")}</span>`;

		$body.html(`
			${p.restricted ? `<div class="alert alert-danger">${__("Restricted patient: access is audited.")}</div>` : ""}
			${hidden}
			<div class="card-box"><h4 style="margin:0">${esc(p.patient_name)} <span class="muted">${esc(p.name)}</span></h4>
				<div>${esc(p.sex || "")} · ${p.age != null ? esc(Math.floor(p.age)) + " " + __("yrs") : ""} · ${__("Blood group")}: ${esc(p.blood_group || "-")} · ${esc(p.mobile || "")}</div>
				<div style="margin-top:6px">${__("Allergies")}: ${allergies}</div></div>
			<div class="grid">
				<div class="card-box"><h5>${__("Active problems (ICD-11)")}</h5>${problems}</div>
				<div class="card-box"><h5>${__("Current visit")}</h5>${current}</div>
				<div class="card-box"><h5>${__("Latest vitals")}</h5>${vit}</div>
			</div>
			<div class="card-box"><h5>${__("Vitals trend")}</h5><div class="hmis-chart"></div></div>
			<div class="grid">
				<div class="card-box" style="grid-column:span 2"><h5>${__("Encounter history")}</h5>${encounters}</div>
				<div class="card-box"><h5>${__("Lab results")}</h5>${labs}</div>
			</div>`);
		vitals_chart($body.find(".hmis-chart")[0], d.vitals || []);

		$body.find(".hmis-bg").on("click", () => frappe.prompt(
			[{ fieldname: "reason", fieldtype: "Small Text", label: __("Clinical reason (audited, authority notified)"), reqd: 1 }],
			(v) => frappe.call("hmis.api.emr.request_break_glass", { patient: p.name, reason: v.reason }).then(() => load(p.name)),
			__("Emergency (break-glass) access"), __("Grant")));
		$body.find(".hmis-req").on("click", () => frappe.prompt(
			[{ fieldname: "company", fieldtype: "Link", options: "Company", label: __("Company"), reqd: 1, default: frappe.defaults.get_user_default("Company") },
			 { fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 },
			 { fieldname: "hours", fieldtype: "Int", label: __("Hours"), default: 24 }],
			(v) => frappe.call("hmis.api.emr.request_access", { patient: p.name, ...v }).then(() => frappe.show_alert(__("Request sent to the record authority"))),
			__("Request record access"), __("Send")));
	}

	function load(patient) {
		page.__patient = patient;
		if (patient_field.get_value() !== patient) patient_field.set_value(patient);
		frappe.set_route("hmis-patient-emr", patient);
		$body.html(`<div class="muted">${__("Loading...")}</div>`);
		frappe.call({ method: "hmis.api.emr.get_patient_emr", args: { patient } })
			.then((r) => render(r.message))
			.catch(() => $body.html(`<div class="alert alert-danger">${__("Could not load the record")}</div>`));
	}

	wrapper.hmis_load = load;
	const route = frappe.get_route();
	if (route[1]) load(route[1]);
};

frappe.pages["hmis-patient-emr"].on_page_show = function (wrapper) {
	const route = frappe.get_route();
	const page_patient = wrapper.page && wrapper.page.__patient;
	if (route[1] && wrapper.hmis_load && route[1] !== page_patient) wrapper.hmis_load(route[1]);
};
