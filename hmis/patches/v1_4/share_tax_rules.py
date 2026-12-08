"""Doctor share 1.4.1: tax rule masters, billing-marked discounts, bad-debt actions."""

import frappe


def execute():
	from hmis.setup.custom_fields import install_custom_fields
	from hmis.share.policy import seed

	install_custom_fields()
	frappe.db.sql("update `tabHMIS Share Policy` set discount_reduces_base='Marked at billing' where discount_reduces_base='Doctor-approved only'")
	frappe.db.sql("update `tabHMIS Share Policy` set bad_debt_action='Recover automatically' where bad_debt_action='Recover'")
	seed()
	for name, rule in (("Kenya", "Kenya WHT - professional fees"), ("India", "India TDS 194J - professional fees")):
		if frappe.db.exists("HMIS Share Policy", name) and frappe.db.exists("HMIS Share Tax Rule", rule) \
			and not frappe.db.get_value("HMIS Share Policy", name, "tax_rule"):
			frappe.db.set_value("HMIS Share Policy", name, "tax_rule", rule)
