// Lab Test form under the HMIS lab workflow: verification and release refuse unsaved edits (LAB-009);
// outsourced tests use either typed results or an uploaded report, never both (LAB-013).
frappe.ui.form.on("Lab Test", {
	refresh(frm) {
		if (!frm.doc.hmis_lab_status || frm.is_new()) return;
		const st = frm.doc.hmis_lab_status;
		frm.dashboard.set_headline_alert(`${__("Lab status")}: <b>${__(st)}</b>${frm.doc.hmis_version > 1 ? " · v" + frm.doc.hmis_version : ""}
			${frm.doc.hmis_sample ? " · " + __("Sample") + " " + frappe.utils.escape_html(frm.doc.hmis_sample) : ""}
			${frm.doc.hmis_bill ? " · " + __("Bill") + " " + frappe.utils.escape_html(frm.doc.hmis_bill) : ""}`, st === "Released" ? "green" : "blue");
		const call = (method, args) => {
			if (frm.is_dirty()) return frappe.msgprint(__("Save the results first: verification and release apply to saved values only."), __("Unsaved changes"));
			frappe.call("hmis.lab.tests." + method, Object.assign({ tests: [frm.doc.name], seen: { [frm.doc.name]: frm.doc.modified } }, args || {})).then((r) => {
				const sk = (r.message && r.message.skipped) || {};
				if (sk[frm.doc.name]) frappe.msgprint(__("Not done: the test {0}", [sk[frm.doc.name]]));
				frm.reload_doc();
			});
		};
		const grp = __("Lab");
		if (st === "Received") frm.add_custom_button(__("Load to run"), () => call("load"), grp);
		if (["Result Entered", "Verified L1", "Outsourced: Result Received", "Amending"].includes(st) && (frm.doc.hmis_verified_levels || 0) < (frm.doc.hmis_verify_levels || 0))
			frm.add_custom_button(__("Verify L{0}", [(frm.doc.hmis_verified_levels || 0) + 1]), () => call("verify"), grp);
		if (["Result Entered", "Verified L1", "Verified L2", "Outsourced: Result Received", "Amending"].includes(st)) frm.add_custom_button(__("Release"), () => call("release"), grp);
		if (["Result Entered", "Verified L1", "Verified L2", "Outsourced: Result Received"].includes(st))
			frm.add_custom_button(__("Send back"), () => frappe.prompt([{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 }], (v) => call("send_back", v)), grp);
		if (st === "Released") frm.add_custom_button(__("Amend"), () => frappe.prompt([{ fieldname: "addendum", fieldtype: "Small Text", label: __("Addendum: what changed and why"), reqd: 1 }], (v) => call("amend", v)), grp);
		if (frm.doc.hmis_route === "Outsourced" && ["Outsourced: Sent", "Outsourced: Result Received", "Amending"].includes(st) && frm.doc.hmis_result_mode !== "Entry")
			frm.add_custom_button(__("Upload external report"), () => new frappe.ui.FileUploader({ doctype: "Lab Test", docname: frm.doc.name, restrictions: { allowed_file_types: [".pdf", "image/*"], max_file_size: 15 * 1024 * 1024 },
				on_success: (f) => frappe.call("hmis.lab.tests.upload_result", { test: frm.doc.name, file_url: f.file_url }).then(() => frm.reload_doc()) }), grp);
		if (frm.doc.hmis_result_mode) frm.add_custom_button(__("Clear result option ({0})", [__(frm.doc.hmis_result_mode)]), () =>
			frappe.call("hmis.lab.tests.clear_result_mode", { test: frm.doc.name }).then(() => frm.reload_doc()), grp);
		// typed entry is closed once a report is uploaded, and before an outsourced test is sent
		const closed = frm.doc.hmis_result_mode === "Upload" || st === "Outsourced: Pending" || st === "Released" || st === "Cancelled";
		["normal_test_items", "descriptive_test_items"].forEach((t) => frm.set_df_property(t, "read_only", closed ? 1 : 0));
	},
});
