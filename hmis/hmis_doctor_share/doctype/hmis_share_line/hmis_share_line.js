frappe.ui.form.on("HMIS Share Line", {
	refresh(frm) {
		const go = (m, a) => frappe.call({ method: `hmis.share.accrual.${m}`, args: Object.assign({ lines: JSON.stringify([frm.doc.name]) }, a), freeze: true }).then(() => frm.reload_doc());
		if (["Accrued", "Payable"].includes(frm.doc.state)) frm.add_custom_button(__("Hold"), () => frappe.prompt([{ fieldname: "reason", fieldtype: "Small Text", label: __("Reason"), reqd: 1 }], (v) => go("hold", v)));
		if (frm.doc.state === "Held") frm.add_custom_button(__("Release"), () => frappe.prompt([{ fieldname: "note", fieldtype: "Small Text", label: __("Note") }], (v) => go("release", v))).addClass("btn-primary");
		if (!frm.doc.evidence_ok) frm.set_intro(__("Waiting for evidence: no signed note or authorised result yet, so this share is not payable"), "orange");
		if (frm.doc.paid_unrealised) frm.set_intro(__("Paid on billing before the payer paid"), "blue");
		if (frm.doc.adjusts) frm.set_intro(__("Adjustment of {0}: {1}", [frm.doc.adjusts, frm.doc.note || ""]), "blue");
	},
});
