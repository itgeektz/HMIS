# Adapted from Frappe Health (https://github.com/frappe/health), GPL-3.0, (c) earthians Health Informatics Pvt. Ltd. and contributors.
from hmis.healthcare.setup import setup_order_status_codes


def execute():
	setup_order_status_codes()
