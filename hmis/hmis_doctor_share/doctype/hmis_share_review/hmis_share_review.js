frappe.ui.form.on("HMIS Share Review", {
	refresh(frm) {
		const call = (m, a) => frappe.call({ method: `hmis.share.outcomes.${m}`, args: Object.assign({ review: frm.doc.name }, a || {}), freeze: true }).then(() => frm.reload_doc());
		const roles = frappe.user_roles;
		const st = frm.doc.status;
		if (["Proposed", "Confirmed"].includes(st)) {
			if (roles.includes("HMIS Share Approver") || roles.includes("System Manager")) frm.add_custom_button(__("Confirm (management)"), () => call("confirm", { as_role: "management" })).addClass("btn-primary");
			if (roles.includes("HMIS Medical Director")) frm.add_custom_button(__("Confirm (medical)"), () => call("confirm", { as_role: "medical" })).addClass("btn-primary");
			frm.add_custom_button(__("Change reason"), () => frappe.prompt([{ fieldname: "reason_code", fieldtype: "Link", options: "HMIS Rejection Reason", reqd: 1, label: __("Reason") }],
				(v) => call("confirm", { reason_code: v.reason_code, as_role: roles.includes("HMIS Medical Director") ? "medical" : "management" })));
		}
		if (st === "Notified") {
			frm.set_intro(__("Waiting for the doctor until {0}. If there is no answer by then, the decision applies.", [frappe.datetime.str_to_user(frm.doc.dispute_deadline)]), "orange");
			frm.add_custom_button(__("Accept"), () => frappe.prompt([{ fieldname: "comment", fieldtype: "Small Text", label: __("Comment") }], (v) => call("respond", { accept: 1, comment: v.comment }))).addClass("btn-primary");
			frm.add_custom_button(__("Dispute"), () => frappe.prompt([{ fieldname: "comment", fieldtype: "Small Text", label: __("Why"), reqd: 1 }], (v) => call("respond", { accept: 0, comment: v.comment })));
		}
		if (st === "Disputed" && (roles.includes("HMIS Share Approver") || roles.includes("System Manager"))) {
			frm.add_custom_button(__("Hospital absorbs"), () => call("resolve_dispute", { absorb: 1 }));
			frm.add_custom_button(__("Re-propose"), () => frappe.prompt([{ fieldname: "reason_code", fieldtype: "Link", options: "HMIS Rejection Reason", label: __("Reason") }], (v) => call("resolve_dispute", { reason_code: v.reason_code })));
		}
		if (frm.doc.decision) frm.dashboard.add_indicator(frm.doc.decision === "Absorb" ? __("Hospital absorbs") : __("Adjust doctor share"), frm.doc.decision === "Absorb" ? "blue" : "orange");
	},
});
