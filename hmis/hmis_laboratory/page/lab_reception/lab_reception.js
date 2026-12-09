// Sample Reception (LAB-021): scan a tube to receive or reject it, or a handover to receive it in one go.
frappe.pages["lab-reception"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Sample Reception"), single_column: true });
	const E = frappe.utils.escape_html;
	const scan = page.add_field({ fieldname: "scan", label: __("Scan sample or handover barcode"), fieldtype: "Data" });
	const $body = $(`<div style="padding-top:10px"></div>`).appendTo(page.main);
	let handover = null, scanned = [];
	page.add_inner_button(__("Sample Collection"), () => frappe.set_route("lab-collection"));
	page.add_inner_button(__("Lab Tests"), () => frappe.set_route("lab-tests"));
	$(scan.input).on("keydown", (e) => { if (e.key === "Enter") { lookup(scan.get_value()); scan.set_value(""); } });
	setTimeout(() => scan.$input && scan.$input.focus(), 300);

	function lookup(code) {
		code = (code || "").trim();
		if (!code) return;
		if (handover && handover.items.some((i) => i.sample === code)) {
			if (!scanned.includes(code)) scanned.push(code);
			return renderHandover();
		}
		frappe.call("hmis.lab.reception.scan", { code }).then((r) => {
			const d = r.message;
			if (d.kind === "handover") { handover = d.handover; scanned = []; return renderHandover(); }
			handover = null; renderSample(d);
		});
	}

	function renderSample(d) {
		const s = d.sample;
		$body.html(`<div class="hmis-card"><h4>${E(s.sample_no)} <span class="indicator-pill blue">${E(__(s.status))}</span></h4>
			<p><b>${E(s.patient_name)}</b> (${E(s.patient)}) · ${E(s.specimen_type)} · ${E(s.container)}${s.bed ? " · " + __("Bed") + " " + E(s.bed) : ""}</p>
			<p>${__("Collected")}: ${E(s.collected_on || "")} ${s.handover ? "· " + __("Handover") + " " + E(s.handover) : ""}</p>
			<p>${__("Tests")}: ${d.tests.map((t) => E(t.template) + (t.route === "Outsourced" ? " (" + __("outsourced") + ")" : "")).join(", ")}</p>
			<div style="display:flex;gap:8px">${d.can_receive ? `<button class="btn btn-primary btn-sm" data-act="receive">${__("Receive")}</button>` : ""}
			${d.can_reject ? `<button class="btn btn-danger btn-sm" data-act="reject">${__("Reject")}</button>` : ""}</div></div>`);
		$body.find("[data-act=receive]").on("click", () => frappe.call("hmis.lab.reception.receive", { sample: s.name }).then((r) => {
			frappe.show_alert({ message: __("Received: {0} lab tests created", [(r.message || []).length]), indicator: "green" });
			$body.html(`<div class="hmis-muted">${__("Received {0}. Scan the next tube.", [E(s.sample_no)])}</div>`);
		}));
		$body.find("[data-act=reject]").on("click", () => frappe.prompt([
			{ fieldname: "reason", fieldtype: "Link", options: "HMIS Sample Rejection Reason", label: __("Reason"), reqd: 1 },
			{ fieldname: "note", fieldtype: "Small Text", label: __("Note") }],
			(v) => frappe.call("hmis.lab.reception.reject", { sample: s.name, reason: v.reason, note: v.note }).then((r) => {
				frappe.show_alert({ message: __("Rejected; tests returned for recollection"), indicator: "orange" });
				if ((r.message.repeated || []).length) frappe.msgprint(__("Repeated rejection for {0}: section head alerted", [r.message.repeated.join(", ")]));
				$body.empty();
			}), __("Reject sample")));
	}

	function renderHandover() {
		const h = handover;
		const rows = h.items.map((i) => `<tr><td>${E(i.sample)}</td><td>${E(i.patient)}</td><td>${E(i.collected_on || "")}</td>
			<td>${i.received ? "✓ " + __("received") : scanned.includes(i.sample) ? `<span class="indicator-pill green">${__("scanned")}</span>` : i.missing ? __("missing") : ""}</td></tr>`).join("");
		$body.html(`<div class="hmis-card"><h4>${__("Handover")} ${E(h.name)} · ${E(h.collection_point)}</h4>
			<p class="hmis-muted">${__("Scan each tube of the handover, then Receive scanned. Tubes not scanned are reported missing.")}</p>
			<table class="table table-sm"><tr><th>${__("Sample")}</th><th>${__("Patient")}</th><th>${__("Collected")}</th><th></th></tr>${rows}</table>
			<button class="btn btn-primary btn-sm" ${scanned.length ? "" : "disabled"}>${__("Receive scanned")} (${scanned.length})</button></div>`);
		$body.find("button").on("click", () => frappe.call("hmis.lab.reception.receive_handover", { handover: h.name, scanned }).then((r) => {
			const m = r.message;
			frappe.msgprint(__("Received; {0} lab tests created.", [m.lab_tests.length]) + (m.missing.length ? "<br>" + __("Missing: {0}", [m.missing.join(", ")]) : ""));
			handover = null; scanned = []; $body.empty();
		}));
	}
};
