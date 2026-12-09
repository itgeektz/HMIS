// Outsourced Investigations (LAB-008): send tests from any orders to one external centre in one action.
frappe.pages["lab-outsourced"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Outsourced Investigations"), single_column: true });
	const E = frappe.utils.escape_html;
	const sel = new Set();
	let rows = [];
	const status = page.add_field({ fieldname: "status", label: __("Status"), fieldtype: "Select", options: "Pending\nSent to centre", default: "Pending", change: load });
	const patient = page.add_field({ fieldname: "patient", label: __("Patient"), fieldtype: "Link", options: "Patient", change: load });
	const from = page.add_field({ fieldname: "from", label: __("From"), fieldtype: "Date", change: load });
	const to = page.add_field({ fieldname: "to", label: __("To"), fieldtype: "Date", change: load });
	page.set_primary_action(__("Refresh"), load);
	const $bar = $(`<div style="padding:8px 0;display:flex;gap:8px;align-items:end;flex-wrap:wrap"></div>`).appendTo(page.main);
	const $body = $(`<div></div>`).appendTo(page.main);

	function load() {
		frappe.call("hmis.lab.tests.outsourced_list", { status: status.get_value() === "Pending" ? "Pending" : "Sent", patient: patient.get_value(),
			from_date: from.get_value(), to_date: to.get_value() }).then((r) => { rows = r.message || []; sel.clear(); render(); });
	}

	function render() {
		const pending = status.get_value() === "Pending";
		$body.html(`<table class="table table-sm"><thead><tr><th style="width:28px">${pending ? `<input type="checkbox" data-master>` : ""}</th><th>${__("Patient")}</th>
			<th>${__("Lab Test No")}</th><th>${__("Test")}</th><th>${__("Sample No")}</th><th>${__("Bill No")}</th><th>${__("Status")}</th><th>${__("Centre")}</th><th>${__("Expected")}</th></tr></thead>
			<tbody>${rows.map((x) => `<tr><td>${pending ? `<input type="checkbox" data-sel="${E(x.name)}">` : ""}</td><td>${E(x.patient_name)}<br><small>${E(x.patient)}</small></td>
			<td><a href="/app/lab-test/${encodeURIComponent(x.name)}">${E(x.name)}</a></td><td>${E(x.lab_test_name || x.template)}</td><td>${E(x.hmis_sample || "")}</td>
			<td>${E(x.hmis_bill || "")}</td><td>${E(__(x.hmis_lab_status))}</td><td>${E(x.hmis_external_lab || "")}</td><td>${E(x.hmis_expected_date || "")}</td></tr>`).join("")
			|| `<tr><td colspan="9" class="hmis-muted">${__("Nothing here")}</td></tr>`}</tbody></table>`);
		bar();
	}

	function bar() {
		$bar.empty();
		if (!sel.size) return;
		$(`<button class="btn btn-primary btn-sm">${__("Mark as Outsourced")} (${sel.size})</button>`).appendTo($bar).on("click", () => frappe.prompt([
			{ fieldname: "external_lab", fieldtype: "Link", options: "HMIS External Lab", label: __("External centre / lab"), reqd: 1 },
			{ fieldname: "expected_date", fieldtype: "Datetime", label: __("Result expected") },
			{ fieldname: "remarks", fieldtype: "Small Text", label: __("Remarks") }],
			(v) => frappe.call("hmis.lab.tests.mark_outsourced", Object.assign({ tests: [...sel] }, v)).then((r) => {
				frappe.show_alert({ message: __("{0} sent to {1}", [r.message.done.length, v.external_lab]), indicator: "green" }); load();
			}), __("Send to external lab")));
	}

	$body.on("change", "input[data-sel]", (e) => { const n = e.target.dataset.sel; e.target.checked ? sel.add(n) : sel.delete(n); bar(); });
	$body.on("change", "input[data-master]", (e) => { $body.find("input[data-sel]").prop("checked", e.target.checked).each((_i, el) => (e.target.checked ? sel.add(el.dataset.sel) : sel.delete(el.dataset.sel))); bar(); });
	load();
};
