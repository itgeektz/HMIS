# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class HMISClinicalStaff(Document):
	def validate(self):
		if not self.companies:
			frappe.throw(_("Add at least one company"))
		if self.practitioner:
			uid = frappe.db.get_value("Healthcare Practitioner", self.practitioner, "user_id")
			if uid and uid != self.user:
				frappe.throw(_("Practitioner {0} is linked to user {1}").format(self.practitioner, uid))
