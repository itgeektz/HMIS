# Adapted from Frappe Health (https://github.com/frappe/health), GPL-3.0, (c) earthians Health Informatics Pvt. Ltd. and contributors.
import frappe


def execute():
	company = frappe.get_all("Company", filters={"country": "India"})
	if not company:
		return

	from hmis.healthcare.regional.india.abdm.setup import setup

	setup()
