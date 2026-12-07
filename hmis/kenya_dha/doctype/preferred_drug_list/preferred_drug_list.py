# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint, now_datetime


class PreferredDrugList(Document):
	"""Governed by the Pharmacy & Therapeutics committee: approved by someone
	other than the author; editing an approved list starts a new version."""

	def validate(self):
		before = self.get_doc_before_save()
		if self.status == "Approved" and (not before or before.status != "Approved"):
			if not self.flags.hmis_approve:
				frappe.throw(_("Use the Approve action"))
			if self.owner == frappe.session.user and "System Manager" not in frappe.get_roles():
				frappe.throw(_("The author cannot approve their own list (P&T sign-off)"))
			self.approved_by, self.approved_on = frappe.session.user, now_datetime()
		elif before and before.status == "Approved" and self.status == "Approved" and self._content_changed(before):
			self.status, self.version, self.approved_by, self.approved_on = "Draft", cint(self.version) + 1, None, None
		for row in self.lines:
			if not row.hpt_code:
				row.hpt_code = frappe.db.get_value("Terminology Mapping", {"local_item": row.item_code, "code_system": "HPT-GE", "status": "Approved"}, "code")
			if not row.atc_code:
				row.atc_code = frappe.db.get_value("Terminology Mapping", {"local_item": row.item_code, "code_system": "ATC", "status": "Approved"}, "code")

	def _content_changed(self, before):
		key = lambda d: [(r.item_code, r.line_of_therapy, r.patient_group, r.dose_rule, r.frequency, r.duration_days) for r in d.lines]
		return key(before) != key(self) or before.icd11_codes != self.icd11_codes
