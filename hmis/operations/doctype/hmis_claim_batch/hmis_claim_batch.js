frappe.ui.form.on("HMIS Claim Batch", {
	refresh(frm) {
		if (frm.is_new()) return;
		const call = (method, args, msg) => frappe.call({ method: `hmis.ops.claims.${method}`, args: { batch: frm.doc.name, ...args }, freeze: true })
			.then((r) => { if (msg) frappe.show_alert({ message: msg(r.message), indicator: "green" }); frm.reload_doc(); });
		if (!frm.doc.submitted_on) {
			frm.add_custom_button(__("Get Payer Invoices"), () => call("get_invoices", {}, (n) => __("{0} invoice(s) added", [n])));
			frm.add_custom_button(__("Mark Submitted to Payer"), () => frappe.prompt(
				[{ fieldname: "payer_reference", fieldtype: "Data", label: __("Payer reference") }],
				(v) => call("submit_to_payer", v, () => __("Submitted")), __("Submit claim")));
		} else if (frm.doc.status !== "Closed") {
			frm.add_custom_button(__("Post Remittance"), () => call("record_remittance", {}, (r) => __("Posted {0}", [[r.payment_entry, ...(r.journal_entries || [])].filter(Boolean).join(", ") || __("nothing new")])), __("Remittance"));
			frm.add_custom_button(__("Lump-sum Remittance"), () => frappe.prompt(
				[{ fieldname: "lump_sum", fieldtype: "Currency", label: __("Amount received"), reqd: 1 }],
				(v) => call("record_remittance", v, () => __("Allocated oldest first and posted")), __("Lump-sum remittance")), __("Remittance"));
		}
	},
});
