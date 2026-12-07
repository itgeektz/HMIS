frappe.pages["terminology-workbench"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Terminology Workbench"), single_column: true });
	const E = hmis_ui.esc, P = hmis_ui.pill;
	const $b = $(`<div style="padding:12px 0"></div>`).appendTo(page.main);
	const sys = page.add_field({ fieldname: "code_system", label: __("Code system"), fieldtype: "Select", options: "SHA\nHPT-GE\nHPT-AC\nATC\nLOINC\nICHI\nICD-11", default: "SHA", change: load });
	const dt = page.add_field({ fieldname: "reference_doctype", label: __("Master"), fieldtype: "Select", options: "Item\nLab Test Template\nClinical Procedure Template", default: "Item", change: load });
	const txt = page.add_field({ fieldname: "txt", label: __("Search"), fieldtype: "Data", change: load });
	page.set_primary_action(__("Refresh"), load);
	page.add_inner_button(__("Waiting for review"), () => frappe.set_route("List", "Terminology Mapping", { status: "Draft" }));

	const HINT = {
		"SHA": __("Key SHA codes by setting (OP/IP) and scheme. Use a rule for distance-based ambulance codes. Never use an 'Others' bucket — give a no-code reason instead."),
		"HPT-GE": __("Generic + strength + form: map on strength-level stock items only."),
		"HPT-AC": __("Active ingredient: used for allergies."),
		"ATC": __("Class code: one per substance/combination, strength does not matter."),
		"LOINC": __("The unit decides the code (mmol/L vs mg/dL). Map panels on the order, results on each parameter."),
		"ICHI": __("Open vs laparoscopic, with/without mesh are different codes."),
		"ICD-11": __("Diagnoses are coded on the encounter, not on masters."),
	};

	function map_dialog(row) {
		const s = sys.get_value();
		const d = new frappe.ui.Dialog({
			title: __("Map {0}", [row.title || row.name]),
			fields: [
				{ fieldname: "code", fieldtype: "Data", label: __("{0} code", [s]) },
				{ fieldname: "display", fieldtype: "Data", label: __("Display") },
				{ fieldname: "relationship", fieldtype: "Select", options: "exact\nbroader\nnarrower\nrelated", default: "exact" },
				{ fieldname: "no_code_reason", fieldtype: "Select", label: __("Or: no code because"), options: "\nIncluded in per diem\nIncluded in case rate\nIncluded in package\nNot covered by scheme\nNo standard code (requested via KNHTS)\nNo charge\nNot a clinical item" },
				{ fieldname: "setting", fieldtype: "Select", options: "Both\nOP\nIP", default: "Both", hidden: s !== "SHA" },
				{ fieldname: "scheme", fieldtype: "Select", options: "Any\nUHC\nPMF\nECCIF", default: "Any", hidden: s !== "SHA" },
				{ fieldname: "rule", fieldtype: "Data", label: __("Rule"), hidden: s !== "SHA", description: "distance_km<=25:SHA-01-001;>25:SHA-01-002" },
				{ fieldname: "unit", fieldtype: "Data", label: __("Result unit"), hidden: s !== "LOINC" },
				{ fieldname: "source_note", fieldtype: "Small Text", label: __("Source / note") },
			],
			primary_action_label: __("Save for review"),
			primary_action(v) {
				frappe.db.insert(Object.assign({ doctype: "Terminology Mapping", reference_doctype: dt.get_value(), local_item: row.name, code_system: s, status: "Draft" }, v))
					.then(() => { d.hide(); frappe.show_alert({ message: __("Saved — another user must approve it"), indicator: "green" }); load(); });
			},
		});
		d.show();
	}

	function load() {
		frappe.call("hmis.dha.api.unmapped", { code_system: sys.get_value(), reference_doctype: dt.get_value(), txt: txt.get_value() }).then((r) => {
			const m = r.message;
			const stats = {};
			(m.stats || []).forEach((s) => { stats[s.code_system] = stats[s.code_system] || {}; stats[s.code_system][s.status] = s.n; });
			const st = stats[sys.get_value()] || {};
			const rows = (m.rows || []).map((x) => `<tr><td>${E(x.name)}</td><td>${E(x.title || "")}</td><td class="text-right"><button class="btn btn-xs btn-default" data-name="${E(x.name)}">${__("Map")}</button></td></tr>`).join("");
			$b.html(`<div class="hmis-card"><div class="hmis-muted">${E(HINT[sys.get_value()] || "")}</div>
				<div style="margin-top:8px">${P(__("Approved") + " " + (st.Approved || 0), "ok")} ${P(__("Draft") + " " + (st.Draft || 0), "warn")} ${P(__("Unmapped shown") + " " + (m.rows || []).length, "bad")}</div></div>
				<div class="hmis-card"><h5>${__("Not yet mapped")}</h5><table class="hmis-table"><thead><tr><th>${__("Code")}</th><th>${__("Name")}</th><th></th></tr></thead><tbody>${rows || `<tr><td colspan="3" class="hmis-muted">${__("Everything is mapped")}</td></tr>`}</tbody></table></div>`);
			$b.find("[data-name]").on("click", (e) => map_dialog((m.rows || []).find((x) => x.name === $(e.currentTarget).data("name"))));
		});
	}
	load();
};
