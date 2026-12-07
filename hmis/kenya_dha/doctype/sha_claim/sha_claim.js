// SHA Claim: revenue protection first — scrubber findings, risk, review, then preview/submit.
frappe.ui.form.on("SHA Claim", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.trigger("render_scrub");
		const api = (m, a) => frappe.call({ method: `hmis.dha.api.${m}`, args: Object.assign({ claim: frm.doc.name }, a || {}), freeze: true }).then((r) => { frm.reload_doc(); return r; });
		const open = ["Open", "Previewed", "Partially Discharged", "Sent Back"].includes(frm.doc.status);
		if (open) {
			frm.add_custom_button(__("Pull lines from visit"), () => api("sync_lines"), __("Claim"));
			frm.add_custom_button(__("Run scrubber"), () => api("scrub"), __("Claim"));
			frm.add_custom_button(__("Change intervention"), () => frappe.prompt([
				{ fieldname: "new_code", fieldtype: "Link", options: "SHA Intervention", label: __("New / add-on intervention"), reqd: 1 },
				{ fieldname: "at", fieldtype: "Datetime", label: __("From"), default: frappe.datetime.now_datetime() },
			], (v) => api("change_intervention", v).then((r) => frappe.show_alert({ message: `${r.message.action}: ${r.message.reason}`, indicator: "green" })), __("Switch or add")), __("Claim"));
			frm.add_custom_button(__("Request override"), () => frappe.new_doc("DHA Override", { reference_doctype: "SHA Claim", reference_name: frm.doc.name }), __("Claim"));
		}
		if (frm.doc.review_status === "Pending Review") {
			frm.add_custom_button(__("Approve"), () => frappe.prompt([{ fieldname: "notes", fieldtype: "Small Text", label: __("Review notes"), reqd: 1 }],
				(v) => api("review_claim", { approve: 1, notes: v.notes }), __("Approve claim")), __("Review"));
			frm.add_custom_button(__("Reject"), () => frappe.prompt([{ fieldname: "notes", fieldtype: "Small Text", label: __("Reason"), reqd: 1 }],
				(v) => api("review_claim", { approve: 0, notes: v.notes }), __("Reject claim")), __("Review"));
		}
		if (open && !frm.doc.previewed) frm.add_custom_button(__("Scrub & preview"), () => api("preview_claim").then((r) => {
			const m = r.message || {};
			if (!m.previewed) frappe.msgprint({ title: __("Not previewed"), message: hmis_ui.esc(m.message || ""), indicator: "orange" });
		})).addClass("btn-primary");
		if (open && frm.doc.previewed) {
			frm.add_custom_button(__("Visit-end OTP & submit"), () => {
				const ip = frm.doc.claim_type === "INPATIENT";
				const emergency = frm.doc.claim_type === "EMERGENCY";
				const fields = [
					{ fieldname: "discharge_status", fieldtype: "Select", label: __("Discharge"), options: "FULL\nPARTIAL", default: "FULL", hidden: !ip,
						description: __("PARTIAL releases the patient/body while documents are pending; FULL must follow within the deadline") },
					{ fieldname: "discharge_reason", fieldtype: "Select", label: __("Reason"), options: "NORMAL\nREFERRED\nAGAINST_MEDICAL_ADVICE\nDECEASED", default: "NORMAL" },
					{ fieldname: "discharge_datetime", fieldtype: "Datetime", label: __("Discharge / death time"), default: frappe.datetime.now_datetime() },
				];
				const go = (v, ref) => api("submit_claim", Object.assign(v, { otp_ref: ref }));
				if (emergency) return frappe.prompt(fields, (v) => go(v), __("Submit ECCIF claim"));
				frappe.call("hmis.dha.api.request_otp", { visit: frm.doc.visit, purpose: "discharge" }).then((r) =>
					hmis_ui.otp_prompt(__("Visit-end consent"), (v) => go(v, (r.message || {}).otp_ref), fields));
			}).addClass("btn-primary");
		}
		if (frm.doc.deadline && open) {
			const left = moment(frm.doc.deadline).diff(moment(), "hours");
			frm.set_intro(left < 0 ? __("Submission deadline has passed") : __("Submit within {0} hours", [left]), left < 24 ? "red" : "orange");
		}
	},
	render_scrub(frm) {
		const f = frm.get_field("scrub_html");
		if (!f) return;
		let data = {};
		try { data = JSON.parse(frm.doc.scrub_result || "{}"); } catch (e) { /* empty */ }
		const risk = data.risk;
		const riskHtml = risk ? `<div style="margin:6px 0">${hmis_ui.pill(__("Risk") + ` ${risk.level} · ${risk.score}`, { Low: "ok", Medium: "warn", High: "bad" }[risk.level])}
			${(risk.signals || []).map((s) => `<div class="hmis-muted" style="font-size:12px">• ${hmis_ui.esc(s.message)}</div>`).join("")}</div>` : "";
		const blocks = (data.findings || []).filter((x) => x.severity === "block").length;
		f.$wrapper.html(`<div class="hmis-card"><h5>${__("Revenue protection")}</h5>
			<div class="hmis-grid" style="margin-bottom:8px">
				<div class="hmis-kpi">${blocks}<small>${__("blocking findings")}</small></div>
				<div class="hmis-kpi">${hmis_ui.money(frm.doc.amount_at_risk)}<small>${__("amount at risk")}</small></div>
				<div class="hmis-kpi">${hmis_ui.esc(frm.doc.review_status || "-")}<small>${__("review")}</small></div>
			</div>${riskHtml}${hmis_ui.findings(data.findings)}</div>`);
	},
});
