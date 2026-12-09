// Sample Collection (LAB-018): OP counter and IPD ward views.
// Selection is kept across actions and the list updates in place (LAB-002/003/004/006); specimen and
// container show on every row (LAB-016).
frappe.pages["lab-collection"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Sample Collection"), single_column: true });
	const E = frappe.utils.escape_html;
	const state = { req: new Set(), smp: new Set(), data: { requests: [], samples: [] } };
	const kind = page.add_field({ fieldname: "kind", label: __("View"), fieldtype: "Select", options: ["OP Counter", "IPD Ward"].join("\n"), default: "OP Counter", change: load });
	const cp = page.add_field({ fieldname: "cp", label: __("Collection point"), fieldtype: "Link", options: "HMIS Collection Point", change: load,
		get_query: () => ({ filters: { kind: kind.get_value(), enabled: 1 } }) });
	const patient = page.add_field({ fieldname: "patient", label: __("Patient"), fieldtype: "Link", options: "Patient", change: load });
	page.set_primary_action(__("Refresh"), load);
	page.add_inner_button(__("Sample Reception"), () => frappe.set_route("lab-reception"));
	page.add_inner_button(__("Lab Tests"), () => frappe.set_route("lab-tests"));
	$(`<div class="hmis-muted" style="padding:4px 0">${__("Select tests, then Generate Sample No; the new samples stay selected so you can collect straight away. Dispatch ends collection.")}</div>`).appendTo(page.main);
	const $bar = $(`<div style="position:sticky;top:0;z-index:2;background:var(--card-bg);padding:8px 0;display:flex;gap:8px;align-items:center;flex-wrap:wrap"></div>`).appendTo(page.main);
	const $body = $(`<div></div>`).appendTo(page.main);

	const chip = (row) => `<span class="indicator-pill no-indicator-dot" style="background:${E(row.container_code || "#eee")}22;border:1px solid ${E(row.container_code || "#ccc")}">${E(row.specimen_type || __("no specimen"))} · ${E(row.container || __("no container"))}${row.container_colour ? " (" + E(row.container_colour) + ")" : ""}</span>`;
	const pill = (t, k) => `<span class="indicator-pill ${k || "gray"}">${E(__(t))}</span>`;

	function load() {
		frappe.call("hmis.lab.collection.worklist", { collection_point: cp.get_value(), kind: kind.get_value(), patient: patient.get_value() }).then((r) => {
			state.data = r.message;
			const live = new Set(state.data.requests.map((x) => x.name));
			state.req = new Set([...state.req].filter((n) => live.has(n)));
			const ls = new Set(state.data.samples.map((x) => x.name));
			state.smp = new Set([...state.smp].filter((n) => ls.has(n)));
			// LAB-003: a patient picked at the counter has all their waiting tests selected by default
			if (patient.get_value() && !state.req.size && !state.smp.size) state.data.requests.forEach((x) => state.req.add(x.name));
			render();
		});
	}

	function master(id, set, rows) {
		const all = rows.length && rows.every((x) => set.has(x.name)), some = rows.some((x) => set.has(x.name));
		return `<input type="checkbox" data-master="${id}" ${all ? "checked" : ""} ${!all && some ? 'data-ind="1"' : ""}>`;
	}

	function render() {
		const d = state.data;
		const reqRows = d.requests.map((x) => `<tr><td><input type="checkbox" data-req="${E(x.name)}" ${state.req.has(x.name) ? "checked" : ""}></td>
			<td><b>${E(x.patient_name)}</b><br><small>${E(x.patient)}</small></td><td>${E(x.template)}${x.outsourced_in_master ? " " + pill("Outsourced", "orange") : ""}</td>
			<td>${chip(x)}</td><td>${pill(x.status, x.status === "Awaiting Recollection" ? "red" : "blue")} ${x.priority !== "Routine" ? pill(x.priority, "red") : ""}</td>
			<td><small>${E(x.bill || x.order_name || "")}</small></td></tr>`).join("");
		const smpRows = d.samples.map((s) => `<tr><td><input type="checkbox" data-smp="${E(s.name)}" ${state.smp.has(s.name) ? "checked" : ""}></td>
			<td><b>${E(s.sample_no || s.name)}</b>${s.recollection_of ? `<br><small>${__("recollection of")} ${E(s.recollection_of)}</small>` : ""}</td>
			<td>${E(s.patient_name)}<br><small>${E(s.patient)}${s.bed ? " · " + __("Bed") + " " + E(s.bed) : ""}</small></td>
			<td>${chip(s)}<br><small>${s.tests.map((t) => E(t.template) + (t.route ? " (" + E(__(t.route)) + ")" : "")).join(", ")}</small></td>
			<td>${pill(s.status, { Labelled: "blue", "Issued to Ward": "purple", Collected: "green", "Handed Over": "orange", Dispatched: "orange" }[s.status])}</td>
			<td><a data-print="${E(s.name)}">${__("Print label")}</a></td></tr>`).join("");
		$body.html(`<div class="hmis-card"><h5>${__("Awaiting sample")} <span class="hmis-muted">${d.requests.length}</span></h5>
			<table class="table table-sm"><thead><tr><th style="width:28px">${master("req", state.req, d.requests)}</th><th>${__("Patient")}</th><th>${__("Test")}</th><th>${__("Specimen · container")}</th><th>${__("Status")}</th><th>${__("Bill / order")}</th></tr></thead>
			<tbody>${reqRows || `<tr><td colspan="6" class="hmis-muted">${__("Nothing waiting")}</td></tr>`}</tbody></table></div>
			<div class="hmis-card"><h5>${__("Samples in collection")} <span class="hmis-muted">${d.samples.length}</span></h5>
			<table class="table table-sm"><thead><tr><th style="width:28px">${master("smp", state.smp, d.samples)}</th><th>${__("Sample No")}</th><th>${__("Patient")}</th><th>${__("Specimen · tests")}</th><th>${__("Status")}</th><th></th></tr></thead>
			<tbody>${smpRows || `<tr><td colspan="6" class="hmis-muted">${__("No samples in collection")}</td></tr>`}</tbody></table></div>`);
		$body.find("input[data-ind]").each((_i, el) => (el.indeterminate = true));
		bar();
	}

	function selectedSamples() { return state.data.samples.filter((s) => state.smp.has(s.name)); }

	function bar() {
		$bar.empty();
		const ipd = kind.get_value() === "IPD Ward";
		if (state.req.size) {
			$(`<button class="btn btn-primary btn-sm">${__("Generate Sample No")} (${state.req.size})</button>`).appendTo($bar).on("click", generate);
		}
		const sel = selectedSamples();
		if (sel.length) {
			const st = new Set(sel.map((s) => s.status));
			if (ipd && st.has("Labelled")) $(`<button class="btn btn-default btn-sm">${__("Issue to ward")}</button>`).appendTo($bar).on("click", () => act("issue_to_ward"));
			if ([...st].some((x) => ["Labelled", "Issued to Ward"].includes(x))) $(`<button class="btn btn-primary btn-sm">${__("Collect Sample")}</button>`).appendTo($bar).on("click", collect);
			if (ipd && st.has("Collected")) $(`<button class="btn btn-default btn-sm">${__("Hand over")}</button>`).appendTo($bar).on("click", handover);
			if ([...st].some((x) => ["Collected", "Handed Over", "Dispatched"].includes(x))) {
				const reqs = sel.flatMap((s) => s.tests.filter((t) => !t.route).map((t) => t.request));
				if (reqs.length) {
					const $box = $(`<label style="margin:0 4px"><input type="checkbox" class="out-box"> ${__("Outsourced")}</label>`).appendTo($bar);
					frappe.call("hmis.lab.collection.dispatch_default", { requests: reqs }).then((r) => $box.find("input").prop("checked", !!r.message));
					$(`<button class="btn btn-primary btn-sm">${__("Dispatch")}</button>`).appendTo($bar).on("click", () => dispatch(reqs, $box.find("input").is(":checked")));
				}
				$(`<button class="btn btn-default btn-sm">${__("De-Collect")}</button>`).appendTo($bar).on("click", decollect);
			}
		}
		if (!$bar.children().length) $bar.html(`<span class="hmis-muted">${__("Select tests or samples to see actions")}</span>`);
	}

	function generate() {
		if (!cp.get_value()) return frappe.msgprint(__("Choose the collection point first"));
		frappe.call("hmis.lab.collection.generate", { requests: [...state.req], collection_point: cp.get_value() }).then((r) => {
			state.req.clear();
			(r.message || []).forEach((n) => state.smp.add(n)); // keep the new samples selected (LAB-004)
			frappe.show_alert({ message: __("Sample numbers generated"), indicator: "green" });
			load();
		});
	}

	function collect() {
		const sel = selectedSamples().filter((s) => ["Labelled", "Issued to Ward"].includes(s.status)).map((s) => s.name);
		const ipd = kind.get_value() === "IPD Ward";
		const fields = [{ fieldname: "collected_on", fieldtype: "Datetime", label: __("Collected at"), default: frappe.datetime.now_datetime(), reqd: 1 }];
		if (ipd) fields.unshift({ fieldname: "scanned_patient", fieldtype: "Data", label: __("Scan wristband (patient ID)"), reqd: 1 });
		frappe.prompt(fields, (v) => frappe.call("hmis.lab.collection.collect", Object.assign({ samples: sel }, v)).then(() => {
			frappe.show_alert({ message: __("Collected"), indicator: "green" });
			load(); // the collected samples stay selected (LAB-006)
		}), __("Collect Sample"));
	}

	function act(method) {
		const sel = selectedSamples().map((s) => s.name);
		frappe.call("hmis.lab.collection." + method, { samples: sel }).then(load);
	}

	function handover() {
		const sel = selectedSamples().filter((s) => s.status === "Collected").map((s) => s.name);
		frappe.prompt([{ fieldname: "porter", fieldtype: "Data", label: __("Porter (optional)") }], (v) =>
			frappe.call("hmis.lab.collection.hand_over", { samples: sel, porter: v.porter }).then((r) => {
				window.open(frappe.urllib.get_full_url(`/printview?doctype=HMIS%20Sample%20Handover&name=${encodeURIComponent(r.message)}&format=HMIS%20Sample%20Handover%20List`));
				state.smp.clear(); load();
			}), __("Hand over to the lab"));
	}

	function dispatch(reqs, outsourced) {
		frappe.call("hmis.lab.collection.dispatch", { requests: reqs, outsourced: outsourced ? 1 : 0 }).then(() => {
			frappe.show_alert({ message: outsourced ? __("Dispatched as outsourced") : __("Dispatched to the lab"), indicator: "green" });
			load();
		});
	}

	function decollect() {
		const sel = selectedSamples().filter((s) => ["Collected", "Handed Over", "Dispatched"].includes(s.status));
		frappe.prompt([{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 }], (v) =>
			Promise.all(sel.map((s) => frappe.call("hmis.lab.collection.decollect", { sample: s.name, reason: v.reason }))).then(load), __("De-Collect"));
	}

	$body.on("change", "input[data-req]", (e) => { const n = e.target.dataset.req; e.target.checked ? state.req.add(n) : state.req.delete(n); render(); });
	$body.on("change", "input[data-smp]", (e) => { const n = e.target.dataset.smp; e.target.checked ? state.smp.add(n) : state.smp.delete(n); render(); });
	$body.on("change", "input[data-master]", (e) => {
		const isReq = e.target.dataset.master === "req", set = isReq ? state.req : state.smp, rows = isReq ? state.data.requests : state.data.samples;
		rows.forEach((x) => (e.target.checked ? set.add(x.name) : set.delete(x.name)));
		render();
	});
	$body.on("click", "a[data-print]", (e) => frappe.call("hmis.lab.collection.print_label", { sample: e.target.dataset.print }).then((r) => window.open(r.message)));
	load();
};
