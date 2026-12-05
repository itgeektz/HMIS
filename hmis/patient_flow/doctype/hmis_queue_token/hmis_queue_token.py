# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from hmis.engine import tokens as T


class HMISQueueToken(Document):
	def validate(self):
		before = self.get_doc_before_save()
		if before and before.status != self.status and not T.can_transition(before.status, self.status):
			frappe.throw(_("Token cannot move from {0} to {1}").format(before.status, self.status))
		if self.patient and not self.patient_name:
			self.patient_name = frappe.db.get_value("Patient", self.patient, "patient_name")
