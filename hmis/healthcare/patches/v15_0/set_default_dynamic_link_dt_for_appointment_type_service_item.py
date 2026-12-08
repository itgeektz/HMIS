# Adapted from Frappe Health (https://github.com/frappe/health), GPL-3.0, (c) earthians Health Informatics Pvt. Ltd. and contributors.
import frappe


def execute():
	docs = frappe.db.get_all("Appointment Type Service Item")
	for doc in docs:
		frappe.get_doc("Appointment Type Service Item", doc.name)
		if doc.dn:
			doc.db_set("dt", "Medical Department")
