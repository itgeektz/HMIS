frappe.ui.form.on("HMIS Settings", {
	refresh(frm) {
		frm.add_custom_button(__("Rebuild HMIS Workspace"), () =>
			frappe.call({ method: "hmis.setup.workspace.rebuild", freeze: true }).then((r) => {
				const m = r.message || {};
				frappe.show_alert({ message: __("HMIS workspace rebuilt: {0} cards, {1} links, {2} shortcuts", [m.cards, m.links, m.shortcuts]), indicator: "green" });
			}));
	},
});
