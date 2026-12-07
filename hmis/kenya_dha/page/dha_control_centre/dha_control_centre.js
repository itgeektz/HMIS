frappe.pages["dha-control-centre"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("DHA Control Centre"), single_column: true });
	const $b = $(`<div style="padding:12px 0"></div>`).appendTo(page.main);
	const E = hmis_ui.esc, P = hmis_ui.pill, M = hmis_ui.money;
	page.set_primary_action(__("Refresh"), load);
	page.add_inner_button(__("Process queue now"), () => frappe.call("hmis.dha.api.process_outbox").then(load));
	page.add_inner_button(__("Reset circuit"), () => frappe.call("hmis.dha.api.reset_breaker").then(load));
	page.add_inner_button(__("Settings"), () => frappe.set_route("Form", "DHA Settings"));

	const kpi = (v, label, kind) => `<div class="hmis-card"><div class="hmis-kpi" style="${kind ? `color:var(--hmis-${kind})` : ""}">${v}<small>${E(label)}</small></div></div>`;
	const table = (rows, cols) => rows && rows.length ? `<table class="hmis-table"><thead><tr>${cols.map((c) => `<th>${E(c[1])}</th>`).join("")}</tr></thead>
		<tbody>${rows.map((r) => `<tr>${cols.map((c) => `<td>${c[2] ? c[2](r) : E(r[c[0]] ?? "")}</td>`).join("")}</tr>`).join("")}</tbody></table>` : `<div class="hmis-muted">${__("Nothing here")}</div>`;
	const due = (d) => { if (!d) return ""; const h = moment(d).diff(moment(), "hours"); return P(h < 0 ? __("Overdue") : `${h}h`, h < 6 ? "bad" : h < 24 ? "warn" : "off"); };

	function load() {
		frappe.call("hmis.dha.api.control_centre").then((r) => {
			const d = r.message;
			if (!d.enabled) {
				$b.html(`<div class="hmis-card"><h5>${__("Kenya DHA is switched off")}</h5><p class="hmis-muted">${__("Turn it on in DHA Settings. Every feature has its own switch.")}</p></div>`);
				return;
			}
			const br = d.breaker.state;
			const conn = { closed: ["ok", __("Connected")], half_open: ["warn", __("Probing")], open: ["bad", __("DHA unavailable — queuing")] }[br];
			const feats = Object.entries(d.features).map(([k, v]) => P(k.replace("feature_", "").replace(/_/g, " "), v ? "ok" : "off")).join(" ");
			$b.html(`
				<div class="hmis-card" style="display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap">
					<div>${P(d.environment, d.environment === "Production" ? "bad" : d.environment === "UAT" ? "warn" : "info")} ${P(conn[1], conn[0])}
					<span class="hmis-muted">${__("Facility")} ${E(d.facility || "-")} · ${__("Errors (24h)")} ${d.errors_24h}</span></div>
					<div style="max-width:60%">${feats}</div></div>
				<div class="hmis-grid">
					${kpi(M(d.amount_at_risk), __("Claim value at risk (open claims)"), d.amount_at_risk ? "bad" : "ok")}
					${kpi(d.claims_due_24h.length, __("Claims due within 24h"), d.claims_due_24h.length ? "warn" : null)}
					${kpi(d.review_queue.length, __("Claims waiting for review"), d.review_queue.length ? "warn" : null)}
					${kpi(d.shr_compliance_pct == null ? "–" : d.shr_compliance_pct + "%", __("SHR records confirmed (30 days)"), d.shr_compliance_pct != null && d.shr_compliance_pct < 95 ? "warn" : "ok")}
					${kpi(d.outbox.Pending + d.outbox.Failed, __("Queued DHA calls"), d.outbox.Dead ? "bad" : null)}
					${kpi(d.unmapped_billed, __("Unmapped lines on open claims"), d.unmapped_billed ? "bad" : "ok")}
					${kpi(d.preauths.CLARIFICATION_REQUESTED, __("Preauths needing correction"), d.preauths.CLARIFICATION_REQUESTED ? "bad" : null)}
					${kpi(d.referrals_new, __("New referrals in"), null)}
				</div>
				<div class="hmis-grid" style="grid-template-columns:repeat(auto-fit,minmax(420px,1fr))">
					<div class="hmis-card"><h5>${__("Claims by deadline")}</h5>${table(d.claims_due_24h, [
						["name", __("Claim"), (x) => `<a href="/app/sha-claim/${E(x.name)}">${E(x.name)}</a>`], ["patient_name", __("Patient")], ["claim_type", __("Type")],
						["status", __("Status")], ["deadline", __("Due"), (x) => due(x.deadline)], ["amount_at_risk", __("At risk"), (x) => x.amount_at_risk ? M(x.amount_at_risk) : ""]])}</div>
					<div class="hmis-card"><h5>${__("Review queue (maker-checker)")}</h5>${table(d.review_queue, [
						["name", __("Claim"), (x) => `<a href="/app/sha-claim/${E(x.name)}">${E(x.name)}</a>`], ["patient_name", __("Patient")],
						["risk_level", __("Risk"), (x) => P(`${x.risk_level} ${x.risk_score}`, { Low: "ok", Medium: "warn", High: "bad" }[x.risk_level])], ["total_claimed", __("Value"), (x) => M(x.total_claimed)]])}</div>
					<div class="hmis-card"><h5>${__("Preauths: SHA asked for clarification")}</h5>${table(d.clarifications, [
						["name", __("Preauth"), (x) => `<a href="/app/sha-preauth/${E(x.name)}">${E(x.name)}</a>`], ["patient_name", __("Patient")], ["intervention", __("Code")],
						["sha_notes", __("SHA says"), (x) => `<span class="hmis-muted">${E((x.sha_notes || "").split("\n")[0])}</span>`]])}</div>
					<div class="hmis-card"><h5>${__("Offline queue")}</h5>
						<div style="margin-bottom:6px">${Object.entries(d.outbox).map(([k, v]) => P(`${k} ${v}`, k === "Dead" && v ? "bad" : k === "Failed" && v ? "warn" : "off")).join(" ")}</div>
						${table(d.outbox_due, [["operation", __("Call")], ["deadline", __("Due"), (x) => due(x.deadline)], ["attempts", __("Tries")], ["last_error", __("Last error"), (x) => `<span class="hmis-muted">${E(x.last_error || "")}</span>`]])}</div>
				</div>`);
		});
	}
	load();
	frappe.realtime.on("hmis_dha_deadline", load);
};
