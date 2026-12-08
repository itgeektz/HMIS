// Tanzania pack (hms_tz): active only when HMIS Settings > Enable Tanzania Pack is on
if (frappe.boot && frappe.boot.hmis_tanzania) {
frappe.ui.form.on('Healthcare Service Order', {
    clear_insurance_details: function (frm) {
        if (!frm.doc.insurance_claim) { return }
        frappe.call({
            method: 'hmis.nhif.api.service_order.clear_insurance_details',
            args: {
                'service_order': frm.doc.name
            },
            callback: function (data) {
                if (!data.exc) {
                    frm.reload_doc()
                }
            }
        });
    }
});
}
