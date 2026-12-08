frappe.ui.form.on("HMIS IP Indent", {
	refresh(frm) {
		if (frm.is_new()) return;
		const call = (m, a) => hmis_ip.call(m, Object.assign({ indent: frm.doc.name }, a || {})).then(() => frm.reload_doc());
		if (frm.doc.status === "Waiting for Money") {
			frm.set_intro(__("Some lines are waiting for an advance, credit or preauth. Billing has been told."), "orange");
			frm.add_custom_button(__("Check again"), () => call("hmis.ip.medication.recheck_indent"));
		}
		if (frm.doc.status === "Requested" && frappe.user.has_role("HMIS Pharmacist")) {
			frm.add_custom_button(__("Verify"), () => {
				const fields = [];
				(frm.doc.items || []).forEach((it) => fields.push(
					{ fieldtype: "Section Break", label: `${it.idx}. ${it.item_code}` },
					{ fieldname: `q${it.idx}`, fieldtype: "Float", label: __("Qty to issue"), default: it.qty_requested },
					{ fieldtype: "Column Break" },
					{ fieldname: `s${it.idx}`, fieldtype: "Link", options: "Item", label: __("Substitute with") },
					{ fieldname: `n${it.idx}`, fieldtype: "Data", label: __("Reason / note") }));
				frappe.prompt(fields, (v) => call("hmis.ip.medication.verify_indent", { lines: JSON.stringify((frm.doc.items || []).map((it) => ({
					idx: it.idx, qty_verified: v[`q${it.idx}`], item_code: v[`s${it.idx}`] || it.item_code, note: v[`n${it.idx}`] }))) }), __("Verify indent"));
			}).addClass("btn-primary");
		}
		if (frm.doc.status === "Verified" && frappe.user.has_role("HMIS Pharmacist")) frm.add_custom_button(__("Issue to ward"), () => call("hmis.ip.medication.issue_indent")).addClass("btn-primary");
	},
});
