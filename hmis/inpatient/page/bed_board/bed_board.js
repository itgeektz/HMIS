frappe.pages["bed-board"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Bed Board"), single_column: true });
	const E = frappe.utils.escape_html;
	const $b = $(`<div style="padding:12px 0"></div>`).appendTo(page.main);
	const station = page.add_field({ fieldname: "station", label: __("Nursing station"), fieldtype: "Link", options: "HMIS Nursing Station", change: load });
	const status = page.add_field({ fieldname: "status", label: __("Status"), fieldtype: "Link", options: "HMIS Bed Status", change: load });
	page.set_primary_action(__("Refresh"), load);
	page.add_inner_button(__("Emergency registration"), () => frappe.new_doc("HMIS Emergency Registration"));
	page.add_inner_button(__("Housekeeping"), () => frappe.set_route("List", "HMIS Housekeeping Task", { status: ["!=", "Done"] }));

	function load() {
		frappe.call("hmis.ip.beds.bed_board", { station: station.get_value() || null }).then((r) => {
			const d = r.message;
			const want = status.get_value();
			const legend = (d.statuses || []).map((s) => `<span class="hmis-pill off" style="border-left:8px solid ${E(s.colour || "#999")}">${E(s.name)} · ${d.counts[s.name] || 0}</span>`).join(" ");
			const wards = {};
			d.beds.filter((b) => !want || b.status === want).forEach((b) => (wards[b.ward || __("Unassigned")] = wards[b.ward || __("Unassigned")] || []).push(b));
			const html = Object.entries(wards).map(([w, beds]) => `<div class="hmis-card"><h5>${E(w)} <span class="hmis-muted">${beds.length} ${__("beds")}</span></h5>
				<div style="display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:8px">${beds.map((b) => `
				<div class="hmis-bed" data-bed="${E(b.name)}" data-adm="${E(b.admission || "")}" style="border:1px solid var(--border-color);border-left:8px solid ${E(b.colour || "#999")};border-radius:8px;padding:8px;cursor:pointer">
					<div style="font-weight:600">${E(b.label || b.name)} ${b.isolation ? "⚠" : ""}</div>
					<div class="hmis-muted" style="font-size:11px">${E(b.room_type || "")}${b.gender && b.gender !== "Any" ? " · " + E(b.gender) : ""}</div>
					<div style="font-size:12px;margin-top:4px">${E(b.status)}</div>
					${b.patient_name ? `<div style="font-size:12px"><b>${E(b.patient_name)}</b></div>` : ""}</div>`).join("")}</div></div>`).join("");
			$b.html(`<div style="margin-bottom:10px">${legend}</div>${html || `<div class="hmis-muted">${__("No beds")}</div>`}`);
			$b.find(".hmis-bed").on("click", (e) => {
				const el = $(e.currentTarget);
				if (el.data("adm")) frappe.set_route("Form", "HMIS Admission", el.data("adm"));
				else frappe.set_route("Form", "Healthcare Service Unit", el.data("bed"));
			});
		});
	}
	load();
	frappe.realtime.on("hmis_bed_board", load);
};
