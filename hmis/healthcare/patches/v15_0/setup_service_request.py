# Adapted from Frappe Health (https://github.com/frappe/health), GPL-3.0, (c) earthians Health Informatics Pvt. Ltd. and contributors.
from __future__ import unicode_literals

import frappe

from hmis.healthcare.setup import setup_service_request_masters


def execute():
	frappe.reload_doc("healthcare", "doctype", "Patient Care Type")

	setup_service_request_masters()

	frappe.reload_doc("accounts", "doctype", "sales_invoice")
	frappe.reload_doc("accounts", "doctype", "sales_invoice_item")
