# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class PatientVisit(Document):
	def validate(self):
		if self.payer_type == "Cash":
			self.patient_policy = None
			self.payer_plan = None
		elif not self.patient_policy:
			frappe.throw(_("Select the patient's policy for a {0} visit").format(self.payer_type))
		else:
			pol = frappe.db.get_value("HMIS Patient Policy", self.patient_policy, ["patient", "is_active", "payer_plan"], as_dict=True)
			if not pol or pol.patient != self.patient:
				frappe.throw(_("Policy {0} does not belong to patient {1}").format(self.patient_policy, self.patient))
			if not pol.is_active:
				frappe.msgprint(_("Policy {0} is inactive; services will be billed to the patient").format(self.patient_policy), alert=True)
			self.payer_plan = pol.payer_plan
		if frappe.get_meta("Patient").has_field("hmis_restricted") and frappe.db.get_value("Patient", self.patient, "hmis_restricted"):
			self.restricted = 1
