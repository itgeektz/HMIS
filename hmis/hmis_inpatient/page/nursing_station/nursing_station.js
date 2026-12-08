frappe.pages["nursing-station"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Nursing Station"), single_column: true });
	const E = frappe.utils.escape_html, P = (t, k) => hmis_ip.pill(t, k);
	const $b = $(`<div style="padding:12px 0"></div>`).appendTo(page.main);
	const station = page.add_field({ fieldname: "station", label: __("Station"), fieldtype: "Link", options: "HMIS Nursing Station", reqd: 1, change: load });
	page.set_primary_action(__("Refresh"), load);
	page.add_inner_button(__("Bed board"), () => frappe.set_route("bed-board"));
	page.add_inner_button(__("Ward stock use"), () => frappe.new_doc("HMIS Ward Consumption", { nursing_station: station.get_value() }));
	page.add_inner_button(__("Ward stock indent"), () => frappe.new_doc("HMIS IP Indent", { indent_type: "Ward Stock", nursing_station: station.get_value() }));

	function load() {
		const st = station.get_value();
		if (!st) return $b.html(`<div class="hmis-muted">${__("Pick a nursing station")}</div>`);
		frappe.call("hmis.ip.api.station_worklist", { station: st }).then((r) => {
			const d = r.message;
			const card = (title, rows, render, empty) => `<div class="hmis-card"><h5>${title} <span class="hmis-muted">${rows.length}</span></h5>${rows.length ? rows.map(render).join("") : `<div class="hmis-muted">${empty}</div>`}</div>`;
			const row = (inner, adm) => `<div style="display:flex;justify-content:space-between;gap:8px;padding:6px 0;border-bottom:1px solid var(--border-color);cursor:pointer" data-adm="${E(adm)}">${inner}</div>`;
			$b.html(`<div class="hmis-grid" style="margin-bottom:10px">
					<div class="hmis-kpi">${d.patients.length}<small>${__("Patients")}</small></div>
					<div class="hmis-kpi">${d.due_meds.length}<small>${__("Doses due (next 2 h) or missed")}</small></div>
					<div class="hmis-kpi">${d.arrivals.length}<small>${__("Arrivals / transfers in")}</small></div>
					<div class="hmis-kpi">${d.waiting_money.length}<small>${__("Orders waiting for money")}</small></div></div>
				<div class="hmis-grid" style="grid-template-columns:repeat(auto-fit,minmax(380px,1fr))">
				${card(__("Patients"), d.patients, (p) => row(`<span><b>${E(p.bed_label || p.bed)}</b> ${E(p.patient_name)} ${p.emergency ? P(__("ER"), "bad") : ""}</span>
					<span>${P(__(p.status), p.status === "Admitted" ? "ok" : "warn")} ${p.news2_risk ? P("NEWS2 " + E(p.news2_risk), /high/i.test(p.news2_risk) ? "bad" : "off") : ""}</span>`, p.name), __("No patients"))}
				${card(__("Medicines due"), d.due_meds, (m) => row(`<span>${E((m.scheduled || "").slice(11, 16))} <b>${E(m.item_code)}</b> ${m.high_alert ? P(__("High alert"), "bad") : ""}</span>
					<span>${E(m.patient_name)} ${P(__(m.status), m.status === "Missed" ? "bad" : "info")}</span>`, m.admission), __("Nothing due"))}
				${card(__("Arriving"), d.arrivals, (a) => row(`<span><b>${E(a.patient_name)}</b> → ${E(a.bed || a.to_bed)}</span><span>${E(a.kind)}</span>`, a.admission), __("No arrivals"))}
				${card(__("Discharges"), d.discharges, (a) => row(`<span><b>${E(a.patient_name)}</b> ${E(a.bed)}</span><span>${P(__(a.status), "warn")}</span>`, a.name), __("No discharges in progress"))}
				${card(__("Waiting for money"), d.waiting_money, (w) => row(`<span>${E(w.name)} ${E(w.patient_name || "")}</span><span>${P(__("Waiting"), "warn")}</span>`, w.admission), __("Nothing held"))}
				</div>`);
			$b.find("[data-adm]").on("click", (e) => $(e.currentTarget).data("adm") && frappe.set_route("Form", "HMIS Admission", $(e.currentTarget).data("adm")));
		});
	}
	frappe.db.get_value("HMIS Nursing Station", { name: ["!=", ""] }, "name").then((r) => { if (r.message && r.message.name) station.set_value(r.message.name); });
	setInterval(() => station.get_value() && load(), 60000);
};
