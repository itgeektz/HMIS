// Lab Tests (LAB-022): one row per test with its own number and status. Bulk actions are applied
// test by test; skipped tests are named with the reason. Results are entered on the Lab Test form.
frappe.pages["lab-tests"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Lab Tests"), single_column: true });
	const E = frappe.utils.escape_html;
	const sel = new Set();
	let rows = [];
	const f = {
		status: page.add_field({ fieldname: "status", label: __("Status"), fieldtype: "Select", change: load,
			options: ["", "Received", "In Run", "Result Entered", "Verified L1", "Verified L2", "Amending", "Released", "Outsourced: Pending", "Outsourced: Sent", "Outsourced: Result Received", "Cancelled"].join("\n") }),
		section: page.add_field({ fieldname: "section", label: __("Section"), fieldtype: "Link", options: "Medical Department", change: load }),
		analyser: page.add_field({ fieldname: "analyser", label: __("Analyser"), fieldtype: "Link", options: "HMIS Analyser", change: load }),
		patient: page.add_field({ fieldname: "patient", label: __("Patient"), fieldtype: "Link", options: "Patient", change: load }),
		bill: page.add_field({ fieldname: "bill", label: __("Bill No"), fieldtype: "Link", options: "Sales Invoice", change: load }),
		sample: page.add_field({ fieldname: "sample", label: __("Sample No (scan)"), fieldtype: "Data", change: load }),
	};
	page.set_primary_action(__("Refresh"), load);
	page.add_inner_button(__("Outsourced Investigations"), () => frappe.set_route("lab-outsourced"));
	page.add_inner_button(__("Sample Reception"), () => frappe.set_route("lab-reception"));
	const $hint = $(`<div class="hmis-muted" style="padding:4px 0">${__("Click a test to open it and enter results. Select tests for bulk actions.")}</div>`).appendTo(page.main);
	const $bar = $(`<div style="position:sticky;top:0;z-index:2;background:var(--card-bg);padding:8px 0;display:flex;gap:8px;flex-wrap:wrap"></div>`).appendTo(page.main);
	const $body = $(`<div></div>`).appendTo(page.main);

	function load() {
		const args = {};
		Object.entries(f).forEach(([k, fld]) => { if (fld.get_value()) args[k] = fld.get_value(); });
		frappe.call("hmis.lab.tests.worklist", args).then((r) => {
			rows = r.message || [];
			const live = new Set(rows.map((x) => x.name));
			[...sel].forEach((n) => live.has(n) || sel.delete(n));
			render();
		});
	}

	function render() {
		const all = rows.length && rows.every((x) => sel.has(x.name));
		$body.html(`<table class="table table-sm table-hover"><thead><tr><th style="width:28px"><input type="checkbox" data-master ${all ? "checked" : ""}></th>
			<th>${__("Lab Test No")}</th><th>${__("Test")}</th><th>${__("Patient")}</th><th>${__("Bill No")}</th><th>${__("Sample No")}</th><th>${__("Section")}</th>
			<th>${__("Analyser")}</th><th>${__("Status")}</th><th>${__("TAT")}</th></tr></thead><tbody>
			${rows.map((x) => `<tr data-open="${E(x.name)}" style="cursor:pointer"><td><input type="checkbox" data-sel="${E(x.name)}" ${sel.has(x.name) ? "checked" : ""}></td>
				<td><b>${E(x.name)}</b>${x.hmis_version > 1 ? " v" + x.hmis_version : ""}</td><td>${E(x.lab_test_name || x.template)}</td>
				<td>${E(x.patient_name)}<br><small>${E(x.patient)}</small></td><td>${E(x.hmis_bill || "")}</td><td>${E(x.hmis_sample || "")}</td>
				<td>${E(x.department || "")}</td><td>${E(x.hmis_analyser || "")}</td>
				<td><span class="indicator-pill ${x.hmis_lab_status === "Released" ? "green" : x.hmis_lab_status === "Cancelled" ? "gray" : "blue"}">${E(__(x.hmis_lab_status))}</span></td>
				<td>${x.overdue ? `<span class="indicator-pill red">${__("overdue")}</span>` : x.tat_minutes ? x.tat_minutes + "m" : ""}</td></tr>`).join("")
			|| `<tr><td colspan="10" class="hmis-muted">${__("No tests")}</td></tr>`}</tbody></table>`);
		bar();
	}

	function bar() {
		$bar.empty();
		if (!sel.size) return $bar.html(`<span class="hmis-muted">${__("Select tests to see actions")}</span>`);
		const b = (label, fn, cls) => $(`<button class="btn btn-${cls || "default"} btn-sm">${label}</button>`).appendTo($bar).on("click", fn);
		b(__("Load to run"), () => frappe.prompt([{ fieldname: "analyser", fieldtype: "Link", options: "HMIS Analyser", label: __("Analyser") }],
			(v) => bulk("load", { analyser: v.analyser }), __("Load to run")));
		b(__("Verify"), () => bulk("verify", { seen: seen() }), "primary");
		b(__("Release"), () => bulk("release", { seen: seen() }), "primary");
		b(__("Send back"), () => frappe.prompt([{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 }], (v) => bulk("send_back", v), __("Send back")));
		b(__("Amend"), () => frappe.prompt([{ fieldname: "addendum", fieldtype: "Small Text", label: __("Addendum: what changed and why"), reqd: 1 }], (v) => bulk("amend", v), __("Amend released result")));
		b(__("Print report"), printSel);
	}

	const seen = () => Object.fromEntries(rows.filter((x) => sel.has(x.name)).map((x) => [x.name, x.modified]));

	function bulk(action, extra) {
		frappe.call("hmis.lab.tests." + action, Object.assign({ tests: [...sel] }, extra || {})).then((r) => {
			const m = r.message || { done: [], skipped: {} };
			const sk = Object.entries(m.skipped || {});
			frappe.show_alert({ message: __("{0} done", [m.done.length]), indicator: "green" });
			if (sk.length) frappe.msgprint(__("Skipped:") + "<br>" + sk.map(([n, why]) => `${E(n)}: ${E(why)}`).join("<br>"), __("Some tests were skipped"));
			load();
		});
	}

	function printSel() {
		frappe.call("hmis.lab.tests.print_selection", { tests: [...sel] }).then((r) => {
			const m = r.message;
			if (m.combined.length) frappe.call("hmis.lab.tests.report_html", { tests: m.combined }).then((h) => {
				const w = window.open(""); w.document.write(h.message); w.document.close(); setTimeout(() => w.print(), 400);
			});
			m.separate.forEach((s) => s.file && window.open(s.file)); // uploaded reports print on their own (LAB-014)
			if (Object.keys(m.skipped || {}).length) frappe.show_alert({ message: __("Not released, not printed: {0}", [Object.keys(m.skipped).join(", ")]), indicator: "orange" });
		});
	}

	$body.on("click", "input[data-sel]", (e) => e.stopPropagation());
	$body.on("change", "input[data-sel]", (e) => { const n = e.target.dataset.sel; e.target.checked ? sel.add(n) : sel.delete(n); bar(); });
	$body.on("change", "input[data-master]", (e) => { rows.forEach((x) => (e.target.checked ? sel.add(x.name) : sel.delete(x.name))); render(); });
	$body.on("click", "tr[data-open]", (e) => frappe.set_route("Form", "Lab Test", e.currentTarget.dataset.open));
	load();
};
