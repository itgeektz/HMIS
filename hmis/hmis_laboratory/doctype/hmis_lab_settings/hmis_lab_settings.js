// Lab set-up from one screen: branch code and collection points, then the test mapping and analysers.
frappe.ui.form.on("HMIS Lab Settings", {
	refresh(frm) {
		const g = __("Set up");
		frm.add_custom_button(__("Branch code and collection points"), () => frappe.prompt([
			{ fieldname: "company", fieldtype: "Link", options: "Company", label: __("Company"), reqd: 1, default: frappe.defaults.get_user_default("Company") },
			{ fieldname: "branch_code", fieldtype: "Data", label: __("Lab branch code (e.g. NWH)"), reqd: 1 },
			{ fieldname: "op_counters", fieldtype: "Data", label: __("OP collection counters (comma separated)") },
			{ fieldname: "wards", fieldtype: "Data", label: __("Nursing stations with ward collection (comma separated)") },
		], (v) => frappe.call("hmis.lab.importer.setup_lab", v).then((r) =>
			frappe.msgprint(__("Branch code {0}; collection points added: {1}", [r.message.branch_code, (r.message.collection_points || []).join(", ") || __("none")]))),
		__("Lab branch and collection points")), g);
		const upload = (method, title) => new frappe.ui.FileUploader({ restrictions: { allowed_file_types: [".xlsx"] }, on_success: (f) =>
			frappe.call(method, { file_url: f.file_url }).then((r) => frappe.msgprint(`<pre>${frappe.utils.escape_html(JSON.stringify(r.message, null, 1))}</pre>`, title)) });
		frm.add_custom_button(__("Import test specimen / container mapping"), () => upload("hmis.lab.importer.import_mapping", __("Test mapping imported")), g);
		frm.add_custom_button(__("Import analysers"), () => upload("hmis.lab.importer.import_analysers", __("Analysers imported")), g);
		frm.add_custom_button(__("Sample Collection"), () => frappe.set_route("lab-collection"), __("Open"));
		frm.add_custom_button(__("Lab Tests"), () => frappe.set_route("lab-tests"), __("Open"));
	},
});
