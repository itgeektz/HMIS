// HMIS: live order checks, ICD-11 diagnosis picker and EMR shortcut on Patient Encounter.
(() => {
	const SEVERITY_COLOR = { block: "red", warn: "orange", info: "blue" };
	const CHILD_TRIGGERS = {
		"Drug Prescription": ["drug_code", "medication", "quantity", "hmis_qty", "dosage", "period", "interval", "hmis_patient_pays", "hmis_override_reason", "hmis_preauth_number"],
		"Lab Prescription": ["lab_test_code", "hmis_patient_pays", "hmis_override_reason", "hmis_preauth_number"],
		"Procedure Prescription": ["procedure", "hmis_patient_pays", "hmis_override_reason", "hmis_preauth_number"],
		"Radiology Procedure Prescription": ["radiology_examination_template", "hmis_patient_pays", "hmis_override_reason", "hmis_preauth_number"],
		"Therapy Plan Detail": ["therapy_type", "no_of_sessions", "hmis_patient_pays", "hmis_override_reason"],
	};

	const esc = (s) => frappe.utils.escape_html(String(s ?? ""));

	function render_checks(frm, data) {
		const field = frm.get_field("hmis_order_check_html");
		if (!field) return;
		if (!data || !data.lines || !data.lines.some((l) => l.issues.length || l.payer !== "Patient")) {
			field.$wrapper.html("");
			return;
		}
		const rows = data.lines
			.map((l) => {
				const issues = l.issues
					.map((i) => `<div><span class="indicator-pill ${SEVERITY_COLOR[i.severity] || "gray"}">${esc(i.code)}</span> ${esc(i.message)}</div>`)
					.join("");
				const payer_color = { Insurance: "green", Split: "blue", Patient: "gray" }[l.payer] || "gray";
				return `<tr><td>${esc(l.kind)}</td><td><b>${esc(l.item_code)}</b></td>
					<td><span class="indicator-pill ${payer_color}">${esc(l.payer)}${l.payer === "Split" ? " " + l.coverage_pct + "%" : ""}</span></td>
					<td>${issues || '<span class="text-muted">OK</span>'}</td></tr>`;
			})
			.join("");
		const head = data.blocking
			? `<div class="alert alert-danger">${data.blocking} order(s) blocked. Fix them or enter an override reason on the row.</div>`
			: "";
		field.$wrapper.html(`${head}<table class="table table-bordered table-sm"><thead><tr><th>${__("Type")}</th><th>${__("Item")}</th><th>${__("Payer")}</th><th>${__("Checks")}</th></tr></thead><tbody>${rows}</tbody></table>`);
	}

	const run_checks = frappe.utils.debounce((frm) => {
		if (!frm.doc.patient || frm.doc.docstatus !== 0) return;
		frappe.call({
			method: "hmis.api.orders.check_encounter",
			args: { doc: frm.doc },
			freeze: false,
			callback: (r) => {
				if (!r.message) return;
				frm.__hmis_checks = r.message;
				render_checks(frm, r.message);
				// mirror payer onto rows without dirtying the form
				for (const l of r.message.lines) {
					const [table, idx] = (l.row_name || "").split(":");
					const row = (frm.doc[table] || []).find((d) => String(d.idx) === idx);
					if (row) row.hmis_payer = l.payer;
				}
				["drug_prescription", "lab_test_prescription", "procedure_prescription", "radiology_procedure_prescription", "therapies"].forEach((t) => frm.fields_dict[t] && frm.refresh_field(t));
			},
		});
	}, 600);

	function add_icd11_dialog(frm) {
		const d = new frappe.ui.Dialog({
			title: __("Add ICD-11 Diagnosis"),
			fields: [
				{ fieldname: "query", fieldtype: "Data", label: __("Search code or term"), description: __("e.g. 5A11 or type 2 diabetes") },
				{ fieldname: "results", fieldtype: "HTML" },
				{ fieldname: "icd11_code", fieldtype: "Data", label: __("ICD-11 Code"), reqd: 1 },
				{ fieldname: "diagnosis_title", fieldtype: "Data", label: __("Title") },
				{ fieldname: "diagnosis_type", fieldtype: "Select", options: "Provisional\nFinal\nDifferential", default: "Provisional" },
				{ fieldname: "is_primary", fieldtype: "Check", label: __("Primary"), default: !(frm.doc.hmis_icd11_diagnoses || []).length },
			],
			primary_action_label: __("Add"),
			primary_action(v) {
				frappe.call("hmis.api.icd11.validate_code", { code: v.icd11_code }).then((r) => {
					if (!r.message.valid) return frappe.msgprint(r.message.error);
					if (v.is_primary) (frm.doc.hmis_icd11_diagnoses || []).forEach((x) => (x.is_primary = 0));
					const row = frm.add_child("hmis_icd11_diagnoses", {
						icd11_code: r.message.code,
						diagnosis_title: v.diagnosis_title,
						diagnosis_type: v.diagnosis_type,
						is_primary: v.is_primary,
						chapter: `${r.message.chapter} - ${r.message.chapter_title}`,
					});
					frm.refresh_field("hmis_icd11_diagnoses");
					d.hide();
					run_checks(frm);
					return row;
				});
			},
		});
		const search = frappe.utils.debounce((txt) => {
			frappe.call("hmis.api.icd11.search", { txt }).then((r) => {
				const items = (r.message || [])
					.map((x) => `<a class="list-group-item hmis-icd" data-code="${esc(x.code)}" data-title="${esc(x.title)}"><b>${esc(x.code)}</b> ${esc(x.title)} <small class="text-muted">${esc(x.source)}</small></a>`)
					.join("");
				const wrap = d.fields_dict.results.$wrapper;
				wrap.html(`<div class="list-group" style="max-height:260px;overflow:auto">${items || `<div class="text-muted">${__("No matches")}</div>`}</div>`);
				wrap.find(".hmis-icd").on("click", function () {
					d.set_value("icd11_code", $(this).data("code"));
					d.set_value("diagnosis_title", $(this).data("title"));
				});
			});
		}, 350);
		d.fields_dict.query.$input.on("input", (e) => search(e.target.value));
		d.show();
	}

	function preferred_drugs(frm) {
		const codes = (frm.doc.hmis_icd11_diagnoses || []).map((d) => d.icd11_code).filter(Boolean);
		if (!codes.length) return frappe.msgprint(__("Add an ICD-11 diagnosis first"));
		frappe.call("hmis.dha.api.preferred_drugs", { diagnoses: codes }).then((r) => {
			const lists = r.message || [];
			if (!lists.length) return frappe.msgprint(__("No approved preferred-drug list for these diagnoses"));
			const d = new frappe.ui.Dialog({ title: __("Preferred drugs"), size: "large", fields: [{ fieldname: "html", fieldtype: "HTML" }] });
			d.fields_dict.html.$wrapper.html(lists.map((l) => `<div class="hmis-card"><h5>${esc(l.condition)} <span class="hmis-muted">· v${l.version} · ${esc(l.source)}</span></h5>
				<table class="hmis-table"><thead><tr><th>${__("Line")}</th><th>${__("Group")}</th><th>${__("Medicine")}</th><th>${__("Dose")}</th><th>${__("Frequency")}</th><th></th></tr></thead><tbody>
				${l.lines.map((x, i) => `<tr><td>${hmis_ui.pill(x.line_of_therapy, x.line_of_therapy === "First-line" ? "ok" : "info")}</td><td>${esc(x.patient_group)}</td>
				<td><b>${esc(x.item_code)}</b><div class="hmis-muted" style="font-size:11px">${esc(x.hpt_code || "")} ${esc(x.atc_code || "")}</div></td>
				<td>${esc(x.dose_rule || "")}</td><td>${esc(x.frequency || "")}${x.duration_days ? ` · ${x.duration_days}d` : ""}</td>
				<td><button class="btn btn-xs btn-primary" data-l="${esc(l.list)}" data-i="${i}">${__("Add")}</button></td></tr>`).join("")}</tbody></table></div>`).join(""));
			d.fields_dict.html.$wrapper.find("[data-l]").on("click", (e) => {
				const l = lists.find((x) => x.list === $(e.currentTarget).data("l"));
				const x = l.lines[$(e.currentTarget).data("i")];
				frm.add_child("drug_prescription", { drug_code: x.item_code, drug_name: x.item_code, comment: [x.dose_rule, x.frequency, x.duration_days ? x.duration_days + " days" : ""].filter(Boolean).join(" · ") });
				frm.refresh_field("drug_prescription");
				frappe.show_alert({ message: __("Added {0}", [x.item_code]), indicator: "green" });
				run_checks(frm);
			});
			d.show();
		});
	}

	frappe.ui.form.on("Patient Encounter", {
		refresh(frm) {
			if (frm.doc.docstatus === 0) frm.add_custom_button(__("Preferred drugs"), () => preferred_drugs(frm), __("HMIS"));
			if (frm.doc.patient) {
				frm.add_custom_button(__("Patient EMR"), () => frappe.set_route("hmis-patient-emr", frm.doc.patient), __("HMIS"));
			}
			if (frm.doc.docstatus === 0) {
				frm.add_custom_button(__("Add ICD-11 Diagnosis"), () => add_icd11_dialog(frm), __("HMIS"));
				frm.add_custom_button(__("Run Order Checks"), () => run_checks(frm), __("HMIS"));
			}
			if (frm.doc.hmis_visit && frm.doc.docstatus === 1) {
				frm.add_custom_button(__("Bill Visit (split payer)"), () => {
					frappe.call("hmis.api.billing.preview_split", { visit: frm.doc.hmis_visit }).then((r) => {
						const m = r.message;
						frappe.confirm(
							__("Payer {0}: {1}<br>Patient: {2}<br>Create draft invoices?", [esc(m.payer || "-"), format_currency(m.payer_total), format_currency(m.patient_total)]),
							() => frappe.call("hmis.api.billing.make_split_invoices", { visit: frm.doc.hmis_visit }).then((x) => {
								frappe.msgprint(Object.values(x.message || {}).map((n) => frappe.utils.get_form_link("Sales Invoice", n, true)).join("<br>"));
							})
						);
					});
				}, __("HMIS"));
			}
			if (frm.doc.hmis_order_checks) {
				try { render_checks(frm, JSON.parse(frm.doc.hmis_order_checks)); } catch (e) { /* ignore */ }
			}
		},
		patient(frm) { run_checks(frm); },
		hmis_warehouse(frm) { run_checks(frm); },
	});

	Object.entries(CHILD_TRIGGERS).forEach(([child, fields]) => {
		const handlers = {};
		fields.forEach((f) => (handlers[f] = (frm) => run_checks(frm)));
		frappe.ui.form.on(child, handlers);
	});
	["drug_prescription", "lab_test_prescription", "procedure_prescription", "radiology_procedure_prescription", "therapies"].forEach((t) => {
		frappe.ui.form.on("Patient Encounter", { [`${t}_remove`]: (frm) => run_checks(frm) });
	});
	frappe.ui.form.on("HMIS Encounter Diagnosis", {
		icd11_code: (frm) => run_checks(frm),
		hmis_icd11_diagnoses_remove: (frm) => run_checks(frm),
	});
})();
