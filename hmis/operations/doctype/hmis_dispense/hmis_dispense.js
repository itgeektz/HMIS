frappe.ui.form.on("HMIS Dispense", {
	refresh(frm) {
		if (frm.doc.encounter) frm.add_custom_button(__("Encounter"), () => frappe.set_route("Form", "Patient Encounter", frm.doc.encounter));
		if (frm.doc.docstatus === 1 && !frm.doc.return_stock_entry) {
			frm.add_custom_button(__("Return All"), () => frappe.confirm(__("Return all dispensed items to {0}?", [frm.doc.warehouse]),
				() => frappe.call("hmis.ops.dispense.make_return", { dispense: frm.doc.name }).then(() => frm.reload_doc())));
		}
	},
});
