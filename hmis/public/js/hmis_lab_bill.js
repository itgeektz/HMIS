// Bills show a lab summary built from the tests; no lab status is stored on the bill (LAB-022).
frappe.ui.form.on("Sales Invoice", {
	refresh(frm) {
		if (frm.is_new() || frm.doc.docstatus !== 1 || !frm.doc.patient) return;
		frappe.call({ method: "hmis.lab.tests.bill_summary", args: { bill: frm.doc.name }, freeze: false }).then((r) => {
			if (r.message && r.message !== "No lab tests") frm.dashboard.add_comment(__("Lab") + ": " + frappe.utils.escape_html(r.message), "blue", true);
		});
	},
});
