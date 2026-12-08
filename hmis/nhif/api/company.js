// Tanzania pack (hms_tz): active only when HMIS Settings > Enable Tanzania Pack is on
if (frappe.boot && frappe.boot.hmis_tanzania) {
frappe.ui.form.on("Company", {
    refresh(frm) {
        frm.set_query("opd_cash_pharmacy", () => {
            return {
                filters: {
                    disabled: 0,
                    company: frm.doc.name,
                    service_unit_type: "Pharmacy",
                }
            }
        });
        frm.set_query("ipd_cash_pharmacy", () => {
            return {
                filters: {
                    disabled: 0,
                    company: frm.doc.name,
                    service_unit_type: "Pharmacy",
                }
            }
        });
    }
});
}
