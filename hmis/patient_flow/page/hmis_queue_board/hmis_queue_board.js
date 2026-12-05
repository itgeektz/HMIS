// Live queue for a service point: call next, desk check-in, register, and the rotating check-in QR.
frappe.pages["hmis-queue-board"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Queue Board"), single_column: true });
	const esc = (s) => frappe.utils.escape_html(String(s ?? ""));
	const $body = $(`<div style="padding:12px 0"></div>`).appendTo(page.main);
	let sp = null;

	const sp_field = page.add_field({
		fieldname: "service_point", label: __("Service Point"), fieldtype: "Link", options: "HMIS Service Point",
		change() { sp = sp_field.get_value(); refresh(); },
	});
	page.set_primary_action(__("Call Next"), () => sp && frappe.call("hmis.api.token.call_next", { service_point: sp }).then((r) => {
		if (r.message) frappe.show_alert({ message: __("Calling {0}", [r.message.token_number]), indicator: "green" });
		else frappe.show_alert(__("Nobody ready"));
		refresh();
	}));
	page.add_inner_button(__("New Desk Token"), () => sp && frappe.prompt(
		[{ fieldname: "provisional_name", fieldtype: "Data", label: __("Name") }, { fieldname: "mobile_no", fieldtype: "Data", label: __("Mobile") }],
		(v) => frappe.call("hmis.api.token.issue_token", { service_point: sp, source: "Desk", ...v }).then(refresh), __("Issue token")));
	page.add_inner_button(__("Show Check-in QR"), () => sp && frappe.call("hmis.api.token.get_service_point_qr", { service_point: sp }).then((r) => {
		const url = r.message.url;
		const qr = r.message.svg || `<div class="text-muted">${__("QR library unavailable; print the link below")}</div>`;
		frappe.msgprint({ title: __("Scan to check in"), message: `<div class="text-center">${qr}<div class="text-muted small" style="word-break:break-all">${esc(url)}</div>
			${r.message.rotate_minutes ? `<div class="small">${__("Refreshes every {0} min", [r.message.rotate_minutes])}</div>` : ""}</div>`, wide: true });
	}));

	function register(token) {
		const d = new frappe.ui.Dialog({
			title: __("Register patient for {0}", [token.token_number]),
			fields: [
				{ fieldname: "patient", fieldtype: "Link", options: "Patient", label: __("Existing patient") },
				{ fieldname: "new_sb", fieldtype: "Section Break", label: __("Or new patient"), depends_on: "eval:!doc.patient" },
				{ fieldname: "first_name", fieldtype: "Data", label: __("First name"), default: token.provisional_name },
				{ fieldname: "last_name", fieldtype: "Data", label: __("Last name") },
				{ fieldname: "sex", fieldtype: "Link", options: "Gender", label: __("Gender") },
				{ fieldname: "dob", fieldtype: "Date", label: __("Date of birth") },
				{ fieldname: "visit_sb", fieldtype: "Section Break", label: __("Visit") },
				{ fieldname: "practitioner", fieldtype: "Link", options: "Healthcare Practitioner", label: __("Practitioner") },
				{ fieldname: "payer_type", fieldtype: "Select", options: "Cash\nInsurance\nCorporate", default: "Cash" },
				{ fieldname: "patient_policy", fieldtype: "Link", options: "HMIS Patient Policy", depends_on: "eval:doc.payer_type!='Cash'",
					get_query: () => ({ filters: { patient: d.get_value("patient"), is_active: 1 } }) },
			],
			primary_action_label: __("Register"),
			primary_action(v) {
				const patient_data = v.patient ? null : { first_name: v.first_name, last_name: v.last_name, sex: v.sex, dob: v.dob };
				frappe.call("hmis.api.token.register_patient", {
					token: token.name, patient: v.patient, patient_data, practitioner: v.practitioner, payer_type: v.payer_type, patient_policy: v.patient_policy,
				}).then((r) => { d.hide(); frappe.show_alert({ message: __("Visit {0}", [r.message.visit]), indicator: "green" }); refresh(); });
			},
		});
		d.show();
	}

	function refresh() {
		if (!sp) { $body.html(`<div class="text-muted">${__("Select a service point")}</div>`); return; }
		frappe.call("hmis.api.token.get_queue", { service_point: sp }).then((r) => {
			const rows = (r.message || []).map((t) => `<tr data-name="${esc(t.name)}">
				<td><b style="font-size:16px">${esc(t.token_number)}</b></td>
				<td>${esc(t.patient_name || t.provisional_name || "")}</td>
				<td><span class="indicator-pill ${t.status === "In Consultation" ? "green" : "blue"}">${esc(t.status)}</span></td>
				<td>${t.triage_level && t.triage_level !== "5" ? `<span class="indicator-pill red">T${esc(t.triage_level)}</span>` : ""}</td>
				<td>${t.queue_position ? "#" + esc(t.queue_position) : ""}</td>
				<td>${t.estimated_wait_minutes != null ? esc(t.estimated_wait_minutes) + " min" : ""}</td>
				<td class="text-right">${t.status === "Checked In" ? `<button class="btn btn-xs btn-primary hmis-reg">${__("Register")}</button>` : ""}
					${t.visit ? `<a class="btn btn-xs btn-default" href="/app/patient-visit/${encodeURIComponent(t.visit)}">${__("Visit")}</a>` : ""}</td></tr>`).join("");
			$body.html(`<table class="table table-hover"><thead><tr><th>${__("Token")}</th><th>${__("Patient")}</th><th>${__("Status")}</th><th></th><th>${__("Pos")}</th><th>${__("Wait")}</th><th></th></tr></thead>
				<tbody>${rows || `<tr><td colspan="7" class="text-muted">${__("Queue is empty")}</td></tr>`}</tbody></table>`);
			$body.find(".hmis-reg").on("click", function () {
				const name = $(this).closest("tr").data("name");
				register((r.message || []).find((x) => x.name === name));
			});
		});
	}

	frappe.realtime.on("hmis_queue_update", (data) => { if (data && data.service_point === sp) refresh(); });
	refresh();
};
