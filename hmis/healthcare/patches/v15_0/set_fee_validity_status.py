# Adapted from Frappe Health (https://github.com/frappe/health), GPL-3.0, (c) earthians Health Informatics Pvt. Ltd. and contributors.
import frappe


def execute():
	validities = frappe.db.get_all("Fee Validity", {"status": "Pending"}, as_list=0)

	for fee_validity in validities:
		frappe.db.set_value("Fee Validity", fee_validity, "status", "Active")
