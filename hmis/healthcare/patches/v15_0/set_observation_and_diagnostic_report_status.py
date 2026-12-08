# Adapted from Frappe Health (https://github.com/frappe/health), GPL-3.0, (c) earthians Health Informatics Pvt. Ltd. and contributors.
import frappe


def execute():
	observations = frappe.db.get_all("Observation", filters={"status": "Disapproved"}, pluck="name")
	for obs in observations:
		frappe.db.set_value("Observation", obs, "status", "Rejected", update_modified=False)

	diagnostic_reports = frappe.db.get_all(
		"Diagnostic Report", filters={"status": "Disapproved"}, pluck="name"
	)
	for d in diagnostic_reports:
		frappe.db.set_value("Diagnostic Report", d, "status", "Rejected", update_modified=False)
