// ER Board: open cases by triage colour with waiting time and missed targets; bays and occupancy.
// Refreshes every 30 s. Actions call hmis.er.case.*; detailed notes and orders go on the encounter.
frappe.pages["er-board"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("ER Board"), single_column: true });
	const E = frappe.utils.escape_html;
	const M = "hmis.er.case.";
	const company = page.add_field({ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", change: load,
		default: frappe.defaults.get_user_default("Company") });
	page.set_primary_action(__("New Arrival"), arrival);
	page.add_inner_button(__("Mass Casualty"), mci);
	page.add_inner_button(__("Today's KPIs"), kpis);
	page.add_inner_button(__("Refresh"), load);
	const $bays = $(`<div style="display:flex;gap:6px;flex-wrap:wrap;padding:6px 0"></div>`).appendTo(page.main);
	const $body = $(`<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(290px,1fr));gap:10px"></div>`).appendTo(page.main);
	let data = { cases: [], bays: [] };

	function load() {
		frappe.call(M + "board", { company: company.get_value() }).then((r) => { data = r.message; render(); });
	}
	function fmt(m) { return m == null ? "" : m < 60 ? `${Math.round(m)} min` : `${Math.floor(m / 60)} h ${Math.round(m % 60)} min`; }
	function render() {
		$bays.html((data.bays || []).map((b) => `<span class="indicator-pill ${b.case ? "red" : "green"}" title="${E(b.case || __("free"))}">${E(b.bay)}</span>`).join(""));
		if (!data.cases.length) { $body.html(`<div class="hmis-muted">${__("No patients in the ER.")}</div>`); return; }
		$body.html(data.cases.map((c) => `
			<div class="frappe-card" data-name="${E(c.name)}" style="padding:10px;border-left:8px solid ${E(c.triage_colour || "#9e9e9e")}">
				<div style="display:flex;justify-content:space-between"><b>${E(c.patient_name || c.patient)}</b><span>${E(c.triage_level || __("Not triaged"))}${c.tews != null ? " · TEWS " + c.tews : ""}</span></div>
				<div class="hmis-muted">${E(c.status)} · ${__("waiting")} ${fmt(c.waiting_min)}${c.bay ? " · " + E(c.bay) : ""}${c.medico_legal ? " · MLC" : ""}${c.mci_batch ? " · " + E(c.mci_batch) : ""}</div>
				<div>${E(c.chief_complaint || "")}</div>
				${(c.alerts || []).map((a) => `<div style="color:var(--red-600)">⚠ ${E(a)}</div>`).join("")}
				<div style="display:flex;gap:4px;flex-wrap:wrap;margin-top:6px">
					<button class="btn btn-xs btn-default" data-act="triage">${c.triage_level ? __("Re-triage") : __("Triage")}</button>
					<button class="btn btn-xs btn-default" data-act="assign">${__("Bay / Doctor")}</button>
					<button class="btn btn-xs btn-default" data-act="treat">${c.encounter ? __("Encounter") : __("See patient")}</button>
					<button class="btn btn-xs btn-default" data-act="${c.status === "Observation" ? "unobs" : "obs"}">${c.status === "Observation" ? __("End observation") : __("Observation")}</button>
					<button class="btn btn-xs btn-primary" data-act="dispose">${__("Disposition")}</button>
					<button class="btn btn-xs btn-link" data-act="open">${__("Open")}</button>
				</div>
			</div>`).join(""));
	}
	$body.on("click", "button[data-act]", function () {
		const name = $(this).closest("[data-name]").data("name");
		const c = data.cases.find((x) => x.name === name);
		({ triage, assign, treat, obs, unobs, dispose, open: () => frappe.set_route("Form", "HMIS ER Case", name) })[$(this).data("act")](c);
	});
	const call = (m, args) => frappe.call({ method: M + m, args, freeze: true }).then((r) => { load(); return r.message; });

	function arrival() {
		frappe.new_doc("HMIS Emergency Registration", { company: company.get_value() });
	}
	function mci() {
		frappe.prompt([{ fieldname: "count", label: __("Number of casualties"), fieldtype: "Int", reqd: 1 },
			{ fieldname: "batch", label: __("Batch (blank = MCI-today)"), fieldtype: "Data" }],
			(v) => call("mass_casualty", { company: company.get_value(), count: v.count, batch: v.batch })
				.then((m) => frappe.msgprint(__("{0} casualties registered in {1}", [m.cases.length, m.batch]))), __("Mass casualty"));
	}
	function triage(c) {
		const sats = data.scale === "SATS";
		const fields = [{ fieldname: "chief_complaint", label: __("Chief complaint"), fieldtype: "Small Text", default: c.chief_complaint }];
		if (sats) fields.push(
			{ fieldname: "mobility", label: __("Mobility"), fieldtype: "Select", options: "\nWalking\nWith help\nStretcher/immobile" },
			{ fieldname: "rr", label: __("Respiratory rate"), fieldtype: "Float" }, { fieldname: "hr", label: __("Heart rate"), fieldtype: "Float" },
			{ fieldname: "sbp", label: __("Systolic BP"), fieldtype: "Float" }, { fieldname: "cb", fieldtype: "Column Break" },
			{ fieldname: "temp", label: __("Temperature °C"), fieldtype: "Float" },
			{ fieldname: "avpu", label: "AVPU", fieldtype: "Select", options: "\nAlert\nVoice\nPain\nUnresponsive" },
			{ fieldname: "trauma", label: __("Trauma"), fieldtype: "Check" }, { fieldname: "spo2", label: "SpO2 %", fieldtype: "Float" },
			{ fieldname: "discriminator", label: __("Emergency sign (upgrades)"), fieldtype: "Select", options: "\nRed\nOrange\nYellow" },
			{ fieldname: "sb", fieldtype: "Section Break" });
		fields.push({ fieldname: "chosen", label: sats ? __("Override level") : __("Level"), fieldtype: "Select", reqd: sats ? 0 : 1,
			options: [""].concat(data.levels.map((l) => l.name)).join("\n") },
			{ fieldname: "reason", label: __("Reason for override"), fieldtype: "Small Text", depends_on: "chosen" });
		frappe.prompt(fields, (v) => call("triage", Object.assign({ case: c.name }, v))
			.then((m) => frappe.show_alert({ message: `${m.level}${m.tews != null ? " · TEWS " + m.tews : ""}`, indicator: "blue" })), __("Triage {0}", [c.patient_name]));
	}
	function assign(c) {
		frappe.prompt([{ fieldname: "bay", label: __("Bay"), fieldtype: "Link", options: "Healthcare Service Unit", default: c.bay },
			{ fieldname: "practitioner", label: __("Doctor"), fieldtype: "Link", options: "Healthcare Practitioner", default: c.practitioner }],
			(v) => call("assign", Object.assign({ case: c.name }, v)), __("Bay / Doctor"));
	}
	function treat(c) {
		if (c.encounter) return frappe.set_route("Form", "Patient Encounter", c.encounter);
		call("start_treatment", { case: c.name, practitioner: c.practitioner }).then((enc) => enc && frappe.set_route("Form", "Patient Encounter", enc));
	}
	function obs(c) { call("start_observation", { case: c.name }); }
	function unobs(c) { call("end_observation", { case: c.name }); }
	function dispose(c) {
		frappe.prompt([
			{ fieldname: "disposition", label: __("Disposition"), fieldtype: "Select", reqd: 1, options: "\nDischarged\nAdmitted\nReferred\nLAMA\nAbsconded\nDied" },
			{ fieldname: "admission_reason", label: __("Admission reason"), fieldtype: "Small Text", depends_on: "eval:doc.disposition=='Admitted'" },
			{ fieldname: "medical_department", label: __("Department"), fieldtype: "Link", options: "Medical Department", depends_on: "eval:doc.disposition=='Admitted'" },
			{ fieldname: "referral_to", label: __("Referred to"), fieldtype: "Data", depends_on: "eval:doc.disposition=='Referred'" },
			{ fieldname: "death_on", label: __("Time of death"), fieldtype: "Datetime", depends_on: "eval:doc.disposition=='Died'" },
			{ fieldname: "cause_of_death", label: __("Cause of death"), fieldtype: "Small Text", depends_on: "eval:doc.disposition=='Died'" },
			{ fieldname: "lama_signed", label: __("Discharge-against-advice form signed"), fieldtype: "Check", depends_on: "eval:doc.disposition=='LAMA'" },
			{ fieldname: "note", label: __("Note"), fieldtype: "Small Text" },
		], (v) => call("dispose", Object.assign({ case: c.name }, v)).then((m) => {
			if (m.admission) frappe.msgprint(__("Admission {0} requested; ER charges moved to it.", [m.admission]));
			else if (m.invoice) frappe.msgprint(__("Draft invoice {0} created.", [m.invoice]));
		}), __("Disposition — {0}", [c.patient_name]));
	}
	function kpis() {
		frappe.call(M + "kpis", { company: company.get_value() }).then((r) => {
			const k = r.message;
			frappe.msgprint(`<table class="table table-bordered">
				<tr><td>${__("Cases")}</td><td>${k.cases}</td></tr>
				<tr><td>${__("Median door-to-triage")}</td><td>${fmt(k.median_door_to_triage_min)}</td></tr>
				<tr><td>${__("Median door-to-doctor")}</td><td>${fmt(k.median_door_to_doctor_min)}</td></tr>
				<tr><td>${__("Median length of stay")}</td><td>${fmt(k.median_length_of_stay_min)}</td></tr>
				<tr><td>${__("Left without being seen")}</td><td>${k.left_without_being_seen}</td></tr>
				<tr><td>${__("By level")}</td><td>${E(JSON.stringify(k.by_level))}</td></tr>
				<tr><td>${__("Dispositions")}</td><td>${E(JSON.stringify(k.dispositions))}</td></tr></table>`, __("ER today"));
		});
	}
	load();
	setInterval(() => { if (frappe.get_route()[0] === "er-board") load(); }, 30000);
};
