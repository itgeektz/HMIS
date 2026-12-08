// Shared inpatient UI: nursing forms, patient history, medication chart, interim bill, approvals.
window.hmis_ip = (function () {
	const E = (s) => frappe.utils.escape_html(s == null ? "" : String(s));
	const M = (v) => format_currency(v || 0);
	const pill = (t, k) => (window.hmis_ui ? hmis_ui.pill(t, k) : `<span class="indicator-pill ${k || ""}">${E(t)}</span>`);
	const call = (method, args, freeze = true) => frappe.call({ method, args, freeze }).then((r) => r.message);

	// ---------------------------------------------------------------- nursing / clinical forms
	function form_picker(screen, ctx) {
		call("hmis.ip.clinical.forms_for", { screen, patient: ctx.patient, admission: ctx.admission }, false).then((forms) => {
			if (!forms || !forms.length) return frappe.msgprint(__("No forms are attached to this screen for this patient. Attach them in Form Template → Where it is used."));
			const d = new frappe.ui.Dialog({ title: __("Nursing forms"), fields: [{ fieldtype: "HTML", fieldname: "h" }] });
			d.fields_dict.h.$wrapper.html(`<div class="hmis-card">${forms.map((f) => `<div style="display:flex;justify-content:space-between;align-items:center;padding:6px 0;border-bottom:1px solid var(--border-color)">
				<span>${E(f.template)} <span class="hmis-muted">· ${E(f.form_type)}</span> ${f.mandatory ? pill(__("Required on admission"), "warn") : ""}</span>
				<button class="btn btn-xs btn-primary" data-t="${E(f.template)}">${__("Fill")}</button></div>`).join("")}</div>`);
			d.fields_dict.h.$wrapper.find("[data-t]").on("click", (e) => { d.hide(); fill_form($(e.currentTarget).data("t"), ctx); });
			d.show();
		});
	}

	function fill_form(template, ctx) {
		call("hmis.ip.clinical.template_fields", { template }, false).then((t) => {
			const fields = [];
			let sec = null;
			t.fields.forEach((f) => {
				if (f.section && f.section !== sec) { fields.push({ fieldtype: "Section Break", label: f.section }); sec = f.section; }
				fields.push({ fieldname: f.fieldname, label: f.label, fieldtype: f.fieldtype, options: f.fieldtype === "Select" ? "\n" + (f.options || "") : f.options, reqd: f.reqd });
			});
			const d = new frappe.ui.Dialog({
				title: `${t.name} (v${t.version})`, size: "large", fields,
				primary_action_label: __("Save"),
				primary_action(v) {
					call("hmis.ip.clinical.save_form", { template, data: JSON.stringify(v), patient: ctx.patient, admission: ctx.admission, visit: ctx.visit }).then((r) => {
						d.hide();
						const msg = r.score != null ? `${__("Score")} ${r.score} · ${E(r.band || "")}${r.action ? "<br>" + E(r.action) : ""}` : __("Saved");
						frappe.msgprint({ title: t.name, message: msg, indicator: r.band && /high|severe/i.test(r.band) ? "red" : "green" });
						ctx.after && ctx.after();
					});
				},
			});
			d.show();
		});
	}

	// ---------------------------------------------------------------- one-click history
	function history(patient, opts = {}) {
		const types = ["Encounter", "Note", "Form", "Vitals", "Lab", "Procedure", "Radiology", "Prescription", "Dispense", "Bedside Test", "Discharge Summary"];
		const d = new frappe.ui.Dialog({
			title: __("Patient history"), size: "extra-large",
			fields: [
				{ fieldname: "author", fieldtype: "Select", label: __("Author"), options: "all\nmine\nteam", default: opts.author || "all", change: load },
				{ fieldtype: "Column Break" },
				{ fieldname: "date_from", fieldtype: "Date", label: __("From"), change: load },
				{ fieldtype: "Column Break" },
				{ fieldname: "date_to", fieldtype: "Date", label: __("To"), change: load },
				{ fieldtype: "Column Break" },
				{ fieldname: "visit_types", fieldtype: "MultiSelect", label: __("Visit types"), options: "OP\nIP\nDaycare\nER", change: load },
				{ fieldtype: "Section Break" },
				{ fieldname: "types", fieldtype: "MultiCheck", label: __("Document types"), columns: 6, options: types.map((t) => ({ label: __(t), value: t, checked: 1 })), on_change: load },
				{ fieldtype: "Section Break" },
				{ fieldname: "out", fieldtype: "HTML" },
			],
		});
		function load() {
			const v = d.get_values(true) || {};
			const sel = d.fields_dict.types.get_checked_options();
			call("hmis.ip.clinical.history", { patient, author: v.author, date_from: v.date_from, date_to: v.date_to,
				doc_types: JSON.stringify(sel.length ? sel : types), visit_types: v.visit_types ? v.visit_types.split(",").map((x) => x.trim()).filter(Boolean).join(",") : null }, false).then((rows) => {
				let day = null;
				const html = (rows || []).map((r) => {
					const dd = (r.at || "").slice(0, 10);
					const head = dd !== day ? `<div class="hmis-muted" style="margin:10px 0 4px;font-weight:600">${E(frappe.datetime.str_to_user(dd))}</div>` : "";
					day = dd;
					return `${head}<div class="hmis-card" style="padding:8px 12px;margin-bottom:6px;cursor:pointer" data-dt="${E(r.doctype)}" data-name="${E(r.name)}">
						${pill(__(r.type), r.mine ? "info" : "off")} <b>${E(__(r.title))}</b> <span class="hmis-muted">${E(r.detail || "")}</span>
						<span class="hmis-muted" style="float:right">${E((r.at || "").slice(11, 16))} · ${E(r.author || "")}${r.admission ? " · " + E(r.admission) : ""}</span></div>`;
				}).join("");
				d.fields_dict.out.$wrapper.html(html || `<div class="hmis-muted">${__("Nothing matches these filters")}</div>`);
				d.fields_dict.out.$wrapper.find("[data-dt]").on("click", (e) => frappe.set_route("Form", $(e.currentTarget).data("dt"), $(e.currentTarget).data("name")));
			});
		}
		d.show();
		load();
	}

	// ---------------------------------------------------------------- medication chart
	function chart(admission, patient) {
		const d = new frappe.ui.Dialog({
			title: __("Medication chart"), size: "extra-large",
			fields: [{ fieldname: "date", fieldtype: "Date", label: __("Date"), default: frappe.datetime.get_today(), change: load }, { fieldtype: "HTML", fieldname: "out" }],
		});
		const colour = { Due: "info", Given: "ok", "Given Late": "warn", Held: "off", Refused: "warn", Missed: "bad" };
		function load() {
			call("hmis.ip.medication.medication_chart", { admission, date: d.get_value("date") }, false).then((rows) => {
				const html = `<table class="hmis-table"><thead><tr><th>${__("Time")}</th><th>${__("Medicine")}</th><th>${__("Dose")}</th><th>${__("Status")}</th><th>${__("By")}</th><th></th></tr></thead><tbody>
					${(rows || []).map((r) => `<tr><td>${E((r.scheduled || "").slice(11, 16))}</td><td><b>${E(r.item_code)}</b> ${r.high_alert ? pill(__("High alert"), "bad") : ""}${r.controlled ? pill(__("Controlled"), "bad") : ""}</td>
					<td>${E(r.dose)} ${E(r.dose_uom || "")} ${E(r.route)} · ${E(r.frequency)}</td><td>${pill(__(r.status), colour[r.status])} ${E(r.reason || "")}</td>
					<td class="hmis-muted">${E(r.given_by || "")}${r.witness ? " / " + E(r.witness) : ""}</td>
					<td>${["Due", "Missed"].includes(r.status) ? `<button class="btn btn-xs btn-primary" data-e="${E(r.name)}" data-h="${r.high_alert || r.controlled ? 1 : 0}">${__("Record")}</button>` : ""}</td></tr>`).join("")}
					</tbody></table>`;
				d.fields_dict.out.$wrapper.html(rows && rows.length ? html : `<div class="hmis-muted">${__("No doses scheduled")}</div>`);
				d.fields_dict.out.$wrapper.find("[data-e]").on("click", (e) => record($(e.currentTarget).data("e"), $(e.currentTarget).data("h"), load));
			});
		}
		function record(entry, witness, done) {
			frappe.prompt([
				{ fieldname: "status", fieldtype: "Select", label: __("Result"), options: "Given\nHeld\nRefused\nMissed", default: "Given" },
				{ fieldname: "scan", fieldtype: "Data", label: __("Scan wristband"), description: __("Admission number or UHID from the band") },
				{ fieldname: "witness", fieldtype: "Link", options: "User", label: __("Witness (second nurse)"), depends_on: "eval:doc.status=='Given'", reqd: witness ? 1 : 0 },
				{ fieldname: "batch_no", fieldtype: "Data", label: __("Batch"), depends_on: "eval:doc.status=='Given'" },
				{ fieldname: "reason", fieldtype: "Data", label: __("Reason"), depends_on: "eval:doc.status!='Given'" },
			], (v) => call("hmis.ip.medication.administer", Object.assign({ entry }, v)).then(done), __("Record dose"));
		}
		d.show();
		load();
	}

	// ---------------------------------------------------------------- interim bill
	function bill(admission) {
		call("hmis.ip.billing.interim_bill", { admission }).then((b) => {
			const payers = Object.entries(b.payers || {}).map(([k, v]) => `<div class="hmis-kpi">${M(v)}<small>${E(k)}</small></div>`).join("");
			const lines = (b.lines || []).map((l) => `<tr><td>${E(frappe.datetime.str_to_user(l.service_date))}</td><td>${E(l.item_name || l.item_code)} <span class="hmis-muted">${E(l.source)}</span></td>
				<td class="text-right">${E(l.qty)}</td><td class="hmis-amount">${M(l.amount)}</td><td class="hmis-amount">${M(l.payer_share)}</td><td class="hmis-amount">${M(l.cash_share)}</td>
				<td><button class="btn btn-xs btn-default" data-c="${E(l.name)}">${__("Payer / co-pay")}</button></td></tr>`).join("");
			const d = new frappe.ui.Dialog({ title: __("Interim bill · {0}", [b.patient_name]), size: "extra-large", fields: [{ fieldtype: "HTML", fieldname: "h" }] });
			d.fields_dict.h.$wrapper.html(`<div class="hmis-grid" style="margin-bottom:10px">
				<div class="hmis-kpi">${M(b.total)}<small>${__("Total")}</small></div>${payers}
				<div class="hmis-kpi">${M(b.patient_share)}<small>${__("Patient share")}</small></div>
				<div class="hmis-kpi">${M(b.deposits)}<small>${__("Advance paid")}</small></div>
				<div class="hmis-kpi" style="color:${b.balance_due > 0 ? "var(--hmis-bad)" : "var(--hmis-ok)"}">${M(b.balance_due)}<small>${b.balance_due >= 0 ? __("Balance due") : __("Refund due")}</small></div></div>
				<table class="hmis-table"><thead><tr><th>${__("Date")}</th><th>${__("Item")}</th><th>${__("Qty")}</th><th>${__("Amount")}</th><th>${__("Payers")}</th><th>${__("Patient")}</th><th></th></tr></thead><tbody>${lines}</tbody></table>`);
			d.fields_dict.h.$wrapper.find("[data-c]").on("click", (e) => {
				const charge = $(e.currentTarget).data("c");
				frappe.prompt([
					{ fieldname: "payer_key", fieldtype: "Data", label: __("Bill to payer"), description: __("e.g. Insurer:PLAN-NAME, Corporate:ACME or Cash") },
					{ fieldname: "copay_pct", fieldtype: "Percent", label: __("Manual co-pay %") },
					{ fieldname: "copay_amount", fieldtype: "Currency", label: __("Manual co-pay amount") },
					{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 },
				], (v) => call("hmis.ip.billing.change_line_payer", Object.assign({ charge }, v)).then((r) => {
					frappe.show_alert(r && r.approval ? { message: __("Sent for approval: {0}", [r.approval]), indicator: "orange" } : { message: __("Updated"), indicator: "green" });
					d.hide(); bill(admission);
				}), __("Change payer or co-pay"));
			});
			d.set_primary_action(__("Print"), () => frappe.utils.print("HMIS Admission", admission, "HMIS Interim Bill"));
			d.show();
		});
	}

	function approval(type, admission, extra = {}) {
		frappe.prompt([
			{ fieldname: "amount", fieldtype: "Currency", label: __("Amount"), reqd: 1, default: extra.amount },
			{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 },
			{ fieldname: "adjust_doctor_share", fieldtype: "Check", label: __("Discount also reduces the doctor's share"), hidden: type !== "Discount" },
		], (v) => call("hmis.ip.billing.request_approval", Object.assign({ request_type: type, admission }, extra, v)).then((name) =>
			frappe.msgprint(__("Approval {0} sent to the designated approvers.", [name]))), __("{0} request", [__(type)]));
	}

	return { E, M, pill, call, form_picker, fill_form, history, chart, bill, approval };
})();
