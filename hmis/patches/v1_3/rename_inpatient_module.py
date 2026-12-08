import frappe


def execute():
	"""v1.3.0 used module "Inpatient", which clashes with Healthcare v16's own module.
	Doctypes now live in "HMIS Inpatient"; drop the old Module Def if it was ours and is empty."""
	if frappe.db.get_value("Module Def", "Inpatient", "app_name") != "hmis":
		return
	for dt in ("DocType", "Page", "Print Format", "Report"):
		frappe.db.sql(f"""update `tab{dt}` set module='HMIS Inpatient' where module='Inpatient'
			and (name like 'HMIS%%' or name in ('bed-board', 'nursing-station'))""")
	if not any(frappe.db.count(dt, {"module": "Inpatient"}) for dt in ("DocType", "Page", "Print Format", "Report")):
		frappe.delete_doc("Module Def", "Inpatient", force=1, ignore_permissions=True)
