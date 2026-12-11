// Patient Visit: the DHA journey (SHA claim lane + SHR lane), payer chain and split preview.
frappe.ui.form.on("Patient Visit", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.trigger("render_journey");
		const step = __("OPD");
		const v = Object.assign({}, frm.doc, { bill: null });
		hmis_opd.actions(v).forEach(([k, label]) => {
			frm.add_custom_button(label, () => hmis_opd.run(k, frm.doc, () => frm.reload_doc()), step);
		});
		frm.add_custom_button(__("OPD Desk"), () => frappe.set_route("opd-desk"), step);
		const g = __("Kenya DHA");
		frm.add_custom_button(__("Payer split preview"), () => frm.trigger("split_preview"), __("Billing"));
		frm.add_custom_button(__("Create payer invoices"), () =>
			frappe.confirm(__("Create one draft invoice per payer?"), () =>
				frappe.call("hmis.dha.payers.make_invoices", { visit: frm.doc.name }).then((r) => {
					frappe.msgprint(Object.entries(r.message || {}).map(([p, n]) => `${hmis_ui.esc(p)}: ${frappe.utils.get_form_link("Sales Invoice", n, true)}`).join("<br>"));
				})), __("Billing"));
		frm.add_custom_button(__("Request credit increase"), () => frappe.new_doc("Credit Limit Request", { visit: frm.doc.name }), __("Billing"));
		frm.add_custom_button(__("New preauth"), () => frappe.new_doc("SHA Preauth", {
			visit: frm.doc.name, patient: frm.doc.patient, company: frm.doc.company, doctor: frm.doc.practitioner, service_type: frm.doc.service_type || "OUTPATIENT",
		}), g);
		if (frm.doc.sha_claim) frm.add_custom_button(__("SHA claim"), () => frappe.set_route("Form", "SHA Claim", frm.doc.sha_claim), g);
		frm.add_custom_button(__("Room upgrade consent"), () => frappe.new_doc("Room Upgrade Consent", { visit: frm.doc.name }), g);
	},

	render_journey(frm) {
		frappe.call({ method: "hmis.dha.api.journey", args: { visit: frm.doc.name }, freeze: false }).then((r) => {
			const j = r.message || {};
			frm.dashboard.clear_headline && frm.dashboard.clear_headline();
			const host = frm.layout.wrapper.find(".hmis-journey-host");
			const el = host.length ? host : $(`<div class="hmis-journey-host" style="padding: 12px 15px 0"></div>`).prependTo(frm.layout.wrapper);
			if (!j.enabled) { el.html(""); return; }
			const next = j.next ? `<div class="hmis-next"><span>${__("Next")}: <b>${hmis_ui.esc(__(j.next.label))}</b> <span class="hmis-muted">· ${hmis_ui.esc(__(j.next.owner))}</span></span>
				<button class="btn btn-primary btn-sm" data-action="${hmis_ui.esc(j.next.action)}">${__("Do it")}</button></div>` : "";
			el.html(`${next}<div class="hmis-journey">${hmis_ui.lane("SHA claim", j.sha)}${hmis_ui.lane("Shared Health Record", j.shr)}</div>`);
			el.find("[data-action]").on("click", (e) => run_action(frm, $(e.currentTarget).data("action"), j));
		});
	},

	split_preview(frm) {
		frappe.call("hmis.dha.payers.preview", { visit: frm.doc.name }).then((r) => {
			const m = r.message;
			const colors = ["#1d6fa5", "#1f8a5b", "#8e44ad", "#b26a00", "#16a085", "#c0392b"];
			const idx = {}; m.payers.forEach((p, i) => (idx[p.payer] = colors[i % colors.length]));
			const legend = m.payers.map((p) => `<span class="hmis-pill off" style="border-left:6px solid ${idx[p.payer]}">${hmis_ui.esc(p.payer)} · ${hmis_ui.money(p.total)}</span>`).join(" ");
			const rows = m.lines.map((l) => {
				const bar = l.split.map((s) => `<span title="${hmis_ui.esc(s.payer + ": " + s.reason)}" style="width:${(100 * s.amount / (l.amount || 1)).toFixed(1)}%;background:${idx[s.payer]}"></span>`).join("");
				return `<tr><td>${hmis_ui.esc(l.item_code)}</td><td class="hmis-amount">${hmis_ui.money(l.amount)}</td><td style="min-width:220px"><div class="hmis-split-bar">${bar}</div>
					<div class="hmis-muted" style="font-size:11px">${l.split.map((s) => `${hmis_ui.esc(s.payer)} ${hmis_ui.money(s.amount)}`).join(" · ")}</div></td></tr>`;
			}).join("");
			const alerts = (m.alerts || []).map((a) => `<div>${hmis_ui.pill("Alert", "warn")} ${hmis_ui.esc(a)}</div>`).join("");
			frappe.msgprint({ title: __("Payer split"), wide: true, message: `<div style="margin-bottom:8px">${legend}</div>${alerts}
				<table class="hmis-table"><thead><tr><th>${__("Item")}</th><th>${__("Amount")}</th><th>${__("Split")}</th></tr></thead><tbody>${rows}</tbody></table>` });
		});
	},
});

function run_action(frm, action, j) {
	const done = () => frm.reload_doc();
	const call = (method, args) => frappe.call({ method: `hmis.dha.api.${method}`, args: Object.assign({ visit: frm.doc.name }, args || {}), freeze: true }).then(done);
	switch (action) {
	case "verify_client":
		frappe.prompt([
			{ fieldname: "id_type", fieldtype: "Select", label: __("ID type"), options: "National ID\nPassport\nBirth Certificate\nAlien ID\nRefugee ID\nMandate Number", default: "National ID" },
			{ fieldname: "id_number", fieldtype: "Data", label: __("ID number"), reqd: 1 },
		], (v) => call("verify_client", v), __("Client Registry"));
		break;
	case "check_eligibility": call("check_eligibility"); break;
	case "start_claim":
		frappe.call("hmis.dha.api.request_otp", { visit: frm.doc.name }).then((r) => {
			const ref = (r.message || {}).otp_ref;
			hmis_ui.otp_prompt(__("Claim consent"), (v) => call("start_claim", { intervention_code: v.intervention_code, otp: v.otp, otp_ref: ref }),
				[{ fieldname: "intervention_code", fieldtype: "Link", options: "SHA Intervention", label: __("Intervention"), reqd: 1,
					get_query: () => ({ filters: { enabled: 1, access_point: ["in", frm.doc.service_type === "INPATIENT" ? ["IP", "OP and IP"] : ["OP", "OP and IP"]] } }) }]);
		});
		break;
	case "open_emergency_claim":
		frappe.prompt([
			{ fieldname: "intervention_code", fieldtype: "Link", options: "SHA Intervention", label: __("Emergency intervention"), reqd: 1, get_query: () => ({ filters: { emergency: 1 } }) },
			{ fieldname: "mode_of_arrival", fieldtype: "Select", options: "\nWalk-in\nAmbulance\nPolice\nReferral", label: __("Mode of arrival") },
			{ fieldname: "brought_by", fieldtype: "Data", label: __("Brought by") },
		], (v) => call("open_emergency_claim", v), __("ECCIF emergency"));
		break;
	case "start_shr_consent":
		frappe.call({ method: "hmis.dha.api.start_shr_consent", args: { visit: frm.doc.name, emergency: frm.doc.emergency ? 1 : 0 }, freeze: true }).then((r) => {
			const res = r.message || {};
			if (res.visit_id) return done();
			hmis_ui.otp_prompt(__("SHR consent"), (v) => call("verify_shr_consent", { consent_id: res.consent_id, otp: v.otp }));
		});
		break;
	case "send_shr_bundle": call("send_shr_bundle"); break;
	case "close_shr_visit":
		hmis_ui.otp_prompt(__("Close SHR visit"), (v) => call("close_shr_visit", { otp: v.otp }));
		break;
	default:
		if (j.claim) frappe.set_route("Form", "SHA Claim", j.claim);
	}
}
