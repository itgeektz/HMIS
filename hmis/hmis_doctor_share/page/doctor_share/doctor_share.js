frappe.pages["doctor-share"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Doctor Share"), single_column: true });
	const E = frappe.utils.escape_html, M = (v) => format_currency(v || 0);
	const $b = $(`<div style="padding:12px 0"></div>`).appendTo(page.main);
	const company = page.add_field({ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company", default: frappe.defaults.get_user_default("Company"), change: load });
	const doctor = page.add_field({ fieldname: "practitioner", label: __("Doctor"), fieldtype: "Link", options: "Healthcare Practitioner", change: load });
	page.set_primary_action(__("Refresh"), load);
	page.add_inner_button(__("Prepare payout"), () => frappe.call({ method: "hmis.share.payout.prepare", args: { company: company.get_value() }, freeze: true }).then((r) => frappe.set_route("Form", "HMIS Share Payout", r.message)));
	page.add_inner_button(__("Record payer outcome"), () => frappe.prompt([
		{ fieldname: "source_doctype", fieldtype: "Select", label: __("Bill type"), options: "Sales Invoice\nHMIS Admission", default: "Sales Invoice" },
		{ fieldname: "source_name", fieldtype: "Dynamic Link", options: "source_doctype", label: __("Bill"), reqd: 1 },
		{ fieldname: "payer_type", fieldtype: "Select", options: "\nInsurer\nSHA\nCorporate", label: __("Payer type") },
		{ fieldname: "billed", fieldtype: "Currency", label: __("Billed to payer"), reqd: 1 },
		{ fieldname: "paid", fieldtype: "Currency", label: __("Received so far") },
		{ fieldname: "approved", fieldtype: "Currency", label: __("Approved by payer (if less)") },
		{ fieldname: "reason_code", fieldtype: "Link", options: "HMIS Rejection Reason", label: __("Reason (for a rejection / short payment)") },
	], (v) => frappe.call({ method: "hmis.share.outcomes.record_payer_outcome", args: v, freeze: true }).then((r) => {
		frappe.msgprint(r.message.review ? __("Review {0} opened for finance, management and the medical team", [r.message.review]) : __("Recorded")); load();
	}), __("Payer outcome")));
	page.add_inner_button(__("Hold doctor"), () => frappe.prompt([{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 }],
		(v) => frappe.call({ method: "hmis.share.accrual.hold", args: { practitioner: doctor.get_value(), company: company.get_value(), reason: v.reason } }).then(load)));
	page.add_inner_button(__("Release doctor"), () => frappe.call({ method: "hmis.share.accrual.release", args: { practitioner: doctor.get_value(), company: company.get_value() } }).then(load));

	function load() {
		const f = { company: company.get_value() };
		if (doctor.get_value()) f.practitioner = doctor.get_value();
		Promise.all([
			frappe.db.get_list("HMIS Share Line", { filters: f, fields: ["practitioner", "state", "sum(gross_share) as gross", "sum(realised_amount - paid_amount) as due", "count(name) as n"], group_by: "practitioner, state", limit: 500 }),
			frappe.db.get_list("HMIS Share Review", { filters: { status: ["in", ["Proposed", "Confirmed", "Notified", "Disputed"]] }, fields: ["name", "source_name", "outcome", "status", "reason_code", "dispute_deadline"], limit: 50 }),
		]).then(([rows, reviews]) => {
			const by = {};
			rows.forEach((r) => { by[r.practitioner] = by[r.practitioner] || {}; by[r.practitioner][r.state] = r; });
			const states = ["Accrued", "Payable", "Held", "Paid", "Adjusted", "Reversed"];
			const body = Object.entries(by).map(([p, s]) => `<tr><td><a href="/app/hmis-share-line?practitioner=${encodeURIComponent(p)}">${E(p)}</a></td>${states.map((k) =>
				`<td class="text-right">${s[k] ? M(k === "Payable" ? s[k].due : s[k].gross) + `<div class="hmis-muted" style="font-size:11px">${s[k].n}</div>` : ""}</td>`).join("")}</tr>`).join("");
			$b.html(`<div class="hmis-card"><h5>${__("Share by doctor and state")}</h5><table class="hmis-table"><thead><tr><th>${__("Doctor")}</th>${states.map((s) => `<th class="text-right">${__(s)}</th>`).join("")}</tr></thead>
				<tbody>${body || `<tr><td colspan="7" class="hmis-muted">${__("No share lines")}</td></tr>`}</tbody></table>
				<div class="hmis-muted" style="font-size:12px">${__("Payable shows what is due now (realised minus paid). Accrued waits for money or evidence. Held waits for a release.")}</div></div>
				<div class="hmis-card"><h5>${__("Open rejection reviews")}</h5><table class="hmis-table"><tbody>${reviews.map((r) => `<tr><td><a href="/app/hmis-share-review/${E(r.name)}">${E(r.name)}</a></td><td>${E(r.source_name)}</td><td>${E(r.outcome)}</td><td>${E(r.reason_code)}</td><td>${E(r.status)}</td><td>${E(r.dispute_deadline || "")}</td></tr>`).join("") || `<tr><td class="hmis-muted">${__("None")}</td></tr>`}</tbody></table></div>`);
		});
	}
	load();
};
