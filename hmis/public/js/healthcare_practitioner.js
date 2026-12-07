// Practitioner licence check against the Health Worker Registry (KMPDC / COC / NCK / PPB).
frappe.ui.form.on("Healthcare Practitioner", {
	refresh(frm) {
		if (frm.is_new()) return;
		const ok = frm.doc.hmis_licence_active;
		if (frm.doc.hmis_registration_number) {
			frm.dashboard.add_indicator(ok ? __("Licence active") : __("Licence not verified"), ok ? "green" : "orange");
		}
		frm.add_custom_button(__("Verify licence"), () =>
			frappe.call({ method: "hmis.dha.api.verify_practitioner", args: { practitioner: frm.doc.name }, freeze: true }).then((r) => {
				const m = r.message || {};
				frappe.msgprint({ title: __("Health Worker Registry"), indicator: m.active ? "green" : "red",
					message: hmis_ui.esc(m.message || (m.active ? __("Active") : __("Not active"))) + (m.cached ? `<br><span class="hmis-muted">${__("DHA unreachable — showing last verified result")}</span>` : "") });
				frm.reload_doc();
			}), __("Kenya DHA"));
	},
});
