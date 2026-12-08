# Adapted from Frappe Health (https://github.com/frappe/health), GPL-3.0, (c) earthians Health Informatics Pvt. Ltd. and contributors.
from frappe.model.utils.rename_field import rename_field


def execute():
	rename_field("Appointment Type Service Item", "medical_department", "dn")
