// OPD Desk: today's outpatients by step, with the next action for each. Front desk registers walk-ins
// and books appointments; nurses record vitals; doctors start consultations; cashiers bill and collect.
frappe.pages["opd-desk"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("OPD Desk"), single_column: true });
	const E = frappe.utils.escape_html;
	const STEPS = [
		["Booked", __("Booked"), "gray"], ["Registered", __("Registered"), "blue"], ["Awaiting Vitals", __("Awaiting vitals"), "orange"],
		["Ready for Consultation", __("Ready for doctor"), "purple"], ["In Consultation", __("With doctor"), "cyan"],
		["Orders Pending", __("Orders / billing"), "yellow"], ["Completed", __("Completed"), "green"], ["Cancelled", __("Cancelled"), "red"],
	];
	const f = {
		company: page.add_field({ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", change: load,
			default: frappe.defaults.get_user_default("Company") }),
		date: page.add_field({ fieldname: "date", label: __("Date"), fieldtype: "Date", default: frappe.datetime.get_today(), change: load }),
		practitioner: page.add_field({ fieldname: "practitioner", label: __("Doctor"), fieldtype: "Link", options: "Healthcare Practitioner", change: load }),
		medical_department: page.add_field({ fieldname: "medical_department", label: __("Department"), fieldtype: "Link", options: "Medical Department", change: load }),
	};
	page.set_primary_action(__("New walk-in"), walk_in);
	page.add_inner_button(__("Book appointment"), book);
	page.add_inner_button(__("Queue board"), () => frappe.set_route("hmis-queue-board"));
	page.add_inner_button(__("Refresh"), load);
	const $counts = $(`<div style="display:flex;gap:6px;flex-wrap:wrap;padding:6px 0"></div>`).appendTo(page.main);
	const $body = $(`<div></div>`).appendTo(page.main);
	let data = { visits: [] };
	let only = null;

	function args() { const a = {}; Object.entries(f).forEach(([k, x]) => { if (x.get_value()) a[k] = x.get_value(); }); return a; }
	function load() { frappe.call("hmis.api.opd.desk", args()).then((r) => { data = r.message; render(); }); }
	function render() {
		$counts.html(STEPS.map(([s, label, c]) => `<span class="indicator-pill ${c}" data-step="${E(s)}" style="cursor:pointer;${only === s ? "outline:2px solid var(--primary)" : ""}">${label}: ${data.counts[s] || 0}</span>`).join("")
			+ (only ? ` <a data-step="">${__("show all")}</a>` : ""));
		const rows = data.visits.filter((v) => !only || v.status === only);
		if (!rows.length) { $body.html(`<div class="hmis-muted" style="padding:20px">${__("No visits.")}</div>`); return; }
		$body.html(`<table class="table table-sm table-hover"><thead><tr><th>${__("Token")}</th><th>${__("Patient")}</th><th>${__("Doctor")}</th><th>${__("Step")}</th>
			<th>${__("Fee")}</th><th>${__("NEWS2")}</th><th>${__("Bill")}</th><th>${__("Lab")}</th><th>${__("Pharmacy")}</th><th>${__("Waiting")}</th><th></th></tr></thead><tbody>
			${rows.map((v) => `<tr data-name="${E(v.name)}">
				<td>${E(v.token_no || "")}</td>
				<td><a href="/app/patient-visit/${encodeURIComponent(v.name)}">${E(v.patient_name || v.patient)}</a><div class="hmis-muted">${E(v.payer_type)}</div></td>
				<td>${E(v.practitioner_name || "")}</td>
				<td>${E(__(v.status))}</td>
				<td>${E(v.consultation_fee_status ? __(v.consultation_fee_status) : "")}</td>
				<td>${v.news2_score != null && v.news2_risk ? `${v.news2_score} <span class="hmis-muted">${E(v.news2_risk)}</span>` : ""}</td>
				<td>${E(v.bill || "")}</td><td>${E(v.labs || "")}</td><td>${E(v.dispense || "")}</td>
				<td>${v.waiting_min != null ? v.waiting_min + " min" : ""}</td>
				<td style="white-space:nowrap">${hmis_opd.actions(v).map(([k, l], i) => `<button class="btn btn-xs ${i === 0 ? "btn-primary" : "btn-default"}" data-act="${k}">${l}</button>`).join(" ")}</td>
			</tr>`).join("")}</tbody></table>`);
	}
	$counts.on("click", "[data-step]", function () { only = $(this).data("step") || null; render(); });
	$body.on("click", "button[data-act]", function () {
		const v = data.visits.find((x) => x.name === $(this).closest("tr").data("name"));
		hmis_opd.run($(this).data("act"), Object.assign({ company: f.company.get_value() }, v), load);
	});

	function walk_in() {
		const d = new frappe.ui.Dialog({
			title: __("New walk-in"),
			fields: [
				{ fieldname: "patient", label: __("Existing patient"), fieldtype: "Link", options: "Patient", description: __("Leave empty to register a new patient") },
				{ fieldname: "sb_new", fieldtype: "Section Break", label: __("New patient"), depends_on: "eval:!doc.patient" },
				{ fieldname: "first_name", label: __("First name"), fieldtype: "Data" }, { fieldname: "last_name", label: __("Last name"), fieldtype: "Data" },
				{ fieldname: "cb1", fieldtype: "Column Break" },
				{ fieldname: "sex", label: __("Sex"), fieldtype: "Link", options: "Gender" }, { fieldname: "dob", label: __("Date of birth"), fieldtype: "Date" },
				{ fieldname: "mobile", label: __("Mobile"), fieldtype: "Data", options: "Phone" },
				{ fieldname: "sb_visit", fieldtype: "Section Break", label: __("Visit") },
				{ fieldname: "practitioner", label: __("Doctor"), fieldtype: "Link", options: "Healthcare Practitioner", reqd: 1 },
				{ fieldname: "payer_type", label: __("Payer"), fieldtype: "Select", options: "Cash\nInsurance\nCorporate", default: "Cash" },
				{ fieldname: "patient_policy", label: __("Policy"), fieldtype: "Link", options: "HMIS Patient Policy", depends_on: "eval:doc.payer_type!='Cash'",
					get_query: () => ({ filters: { patient: d.get_value("patient") } }) },
				{ fieldname: "cb2", fieldtype: "Column Break" },
				{ fieldname: "collect_fee", label: __("Collect consultation fee now"), fieldtype: "Check", default: 1, depends_on: "eval:doc.payer_type=='Cash'" },
				{ fieldname: "mode_of_payment", label: __("Mode of payment"), fieldtype: "Link", options: "Mode of Payment", default: "Cash", depends_on: "eval:doc.collect_fee && doc.payer_type=='Cash'" },
			],
			primary_action_label: __("Register"),
			primary_action(x) {
				if (!x.patient && !(x.first_name && x.sex)) return frappe.msgprint(__("Pick a patient, or enter first name and sex"));
				const pd = x.patient ? null : JSON.stringify({ first_name: x.first_name, last_name: x.last_name, sex: x.sex, dob: x.dob, mobile: x.mobile });
				frappe.call({ method: "hmis.api.opd.register_walk_in", freeze: true, args: { company: f.company.get_value(), practitioner: x.practitioner,
					patient: x.patient, patient_data: pd, payer_type: x.payer_type, patient_policy: x.patient_policy,
					collect_fee: x.payer_type === "Cash" ? x.collect_fee : 0, mode_of_payment: x.mode_of_payment } }).then((r) => {
					d.hide();
					const m = r.message || {};
					frappe.show_alert({ message: __("Registered") + (m.token ? " · " + __("token") + " " + m.token : ""), indicator: "green" });
					load();
				});
			},
		});
		d.show();
	}
	function book() {
		frappe.prompt([
			{ fieldname: "patient", label: __("Patient"), fieldtype: "Link", options: "Patient", reqd: 1 },
			{ fieldname: "practitioner", label: __("Doctor"), fieldtype: "Link", options: "Healthcare Practitioner", reqd: 1 },
			{ fieldname: "appointment_date", label: __("Date"), fieldtype: "Date", reqd: 1, default: frappe.datetime.get_today() },
			{ fieldname: "appointment_time", label: __("Time"), fieldtype: "Time", reqd: 1, default: "09:00:00" },
			{ fieldname: "appointment_type", label: __("Appointment type"), fieldtype: "Link", options: "Appointment Type" },
		], (x) => frappe.call({ method: "hmis.api.visit.book_appointment_with_registration", freeze: true,
			args: Object.assign({ company: f.company.get_value() }, x) }).then(() => { frappe.show_alert({ message: __("Booked"), indicator: "green" }); load(); }), __("Book appointment"));
	}
	load();
	setInterval(() => { if (frappe.get_route()[0] === "opd-desk") load(); }, 30000);
};
