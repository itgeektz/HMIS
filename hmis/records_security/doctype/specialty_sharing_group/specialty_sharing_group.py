# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from hmis.constants import PROTECTED_DOCTYPES


class SpecialtySharingGroup(Document):
	def validate(self):
		depts = [d.medical_department for d in self.departments]
		if len(set(depts)) < 2:
			frappe.throw(_("A sharing group needs at least two different departments"))
		if len(set(depts)) != len(depts):
			frappe.throw(_("A department is listed twice"))
		for d in self.document_types:
			if d.document_type not in PROTECTED_DOCTYPES:
				frappe.throw(_("{0} is not a protected clinical document type").format(d.document_type))
