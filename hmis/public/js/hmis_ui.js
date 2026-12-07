// Shared HMIS UI helpers (loaded by forms and pages)
window.hmis_ui = window.hmis_ui || (() => {
	const esc = (s) => frappe.utils.escape_html(String(s ?? ""));
	const STATE = { done: ["ok", "✓"], active: ["info", "•"], todo: ["off", ""], blocked: ["bad", "!"], warn: ["warn", "!"], off: ["off", "–"] };
	const money = (v) => format_currency(v || 0, frappe.defaults.get_default("currency"));
	const pill = (text, kind) => `<span class="hmis-pill ${kind || "off"}">${esc(text)}</span>`;
	const sev = (s) => ({ block: "bad", warn: "warn", info: "info" }[s] || "off");

	function lane(title, steps, onAction) {
		const items = (steps || []).map((s) => {
			const [kind, glyph] = STATE[s.state] || STATE.todo;
			const due = s.time_left ? pill(s.time_left === "overdue" ? "Overdue" : `Due in ${s.time_left}`, s.time_left === "overdue" ? "bad" : "warn") : "";
			const btn = s.action ? `<button class="btn btn-xs ${s.state === "blocked" ? "btn-danger" : "btn-default"}" data-action="${esc(s.action)}">${esc(__(label_for(s.action)))}</button>` : "";
			return `<li class="hmis-step ${esc(s.state)}"><span class="hmis-dot">${glyph}</span>
				<div><div class="hmis-step-label">${esc(__(s.label))}</div>
				<div class="hmis-step-meta">${esc(s.detail || "")}</div><div class="hmis-step-owner">${esc(__(s.owner || ""))}</div></div>
				<div class="text-right">${due}<div style="margin-top:4px">${btn}</div></div></li>`;
		}).join("");
		return `<div class="hmis-card"><div class="hmis-lane-title"><h5 style="margin:0">${esc(__(title))}</h5></div><ul class="hmis-steps">${items || `<li class="hmis-muted">${__("Switched off")}</li>`}</ul></div>`;
	}

	function label_for(action) {
		return {
			verify_client: "Verify", check_eligibility: "Check", start_claim: "Get consent", open_emergency_claim: "Open ECCIF claim",
			refresh_preauth: "Refresh", preview_claim: "Scrub & preview", review_claim: "Review", submit_claim: "Submit",
			start_shr_consent: "Get consent", send_shr_bundle: "Send now", close_shr_visit: "Close",
		}[action] || action;
	}

	function findings(list) {
		if (!list || !list.length) return `<div class="hmis-muted">${__("No findings")}</div>`;
		return `<ul class="hmis-findings">${list.map((f) => `<li>${pill(f.code, sev(f.severity))}<span>${esc(f.message)}</span>
			<span class="hmis-amount">${f.amount_at_risk ? money(f.amount_at_risk) : ""}</span></li>`).join("")}</ul>`;
	}

	function otp_prompt(title, on_ok, extra_fields) {
		frappe.prompt([...(extra_fields || []), { fieldname: "otp", fieldtype: "Data", label: __("OTP from patient"), reqd: 1, description: __("Sent to the patient's registered phone") }], on_ok, title, __("Confirm"));
	}

	return { esc, pill, money, lane, findings, sev, otp_prompt };
})();
