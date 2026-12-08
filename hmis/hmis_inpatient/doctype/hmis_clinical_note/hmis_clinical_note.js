frappe.ui.form.on("HMIS Clinical Note", {
	refresh(frm) {
		if (frm.is_new()) return;
		const mine = frm.doc.author === frappe.session.user;
		if (mine && !frm.doc.signed) frm.add_custom_button(__("Sign"), () => hmis_ip.call("hmis.ip.clinical.sign_note", { note: frm.doc.name }).then(() => frm.reload_doc())).addClass("btn-primary");
		if (frm.doc.signed || !mine) {
			frm.set_intro(mine ? __("Signed: add an addendum to change it") : __("Written by {0}: only the author edits; you can add an addendum", [frm.doc.author]), "blue");
			frm.add_custom_button(__("Add addendum"), () => frappe.prompt([
				{ fieldname: "body", fieldtype: "Text Editor", label: __("Addendum"), reqd: 1 },
				{ fieldname: "reason", fieldtype: "Data", label: __("Reason"), reqd: 1 },
			], (v) => hmis_ip.call("hmis.ip.clinical.add_addendum", { note: frm.doc.name, body: v.body, reason: v.reason }).then((n) => frappe.set_route("Form", "HMIS Clinical Note", n)), __("Addendum")));
			if (!mine) frm.disable_form();
		}
	},
});
