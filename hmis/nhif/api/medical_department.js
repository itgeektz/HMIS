// Tanzania pack (hms_tz): active only when HMIS Settings > Enable Tanzania Pack is on
if (frappe.boot && frappe.boot.hmis_tanzania) {
frappe.ui.form.on('Medical Department', {
    refresh: function(frm) {
        frm.set_query("main_department", function(){
            return {
                filters:[
                    ["Medical Department", "is_main", "=", 1]
                ]
            };
        });
    }
});
}
