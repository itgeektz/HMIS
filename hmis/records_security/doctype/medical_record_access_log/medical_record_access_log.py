# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class MedicalRecordAccessLog(Document):
	"""Append-only audit trail."""

	def validate(self):
		if not self.is_new():
			frappe.throw(_("Access logs cannot be modified"))

	def on_trash(self):
		if "System Manager" not in frappe.get_roles():
			frappe.throw(_("Access logs cannot be deleted"))
