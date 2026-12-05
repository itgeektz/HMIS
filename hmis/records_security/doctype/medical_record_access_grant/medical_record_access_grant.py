# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_datetime, now_datetime


class MedicalRecordAccessGrant(Document):
	def validate(self):
		if self.valid_from and self.valid_till and get_datetime(self.valid_till) <= get_datetime(self.valid_from):
			frappe.throw(_("Valid Till must be after Valid From"))
		if self.grant_type == "Emergency" and not self.flags.hmis_break_glass and self.is_new():
			frappe.throw(_("Emergency access is created only through the Break-Glass action"))
		before = self.get_doc_before_save()
		status_changed = (before.status if before else "Requested") != self.status
		if status_changed and self.status in ("Approved", "Rejected") and not self.flags.hmis_break_glass:
			self._ensure_authority()
			self.approved_by = frappe.session.user
			self.approved_on = now_datetime()
		if self.is_new() and self.status != "Requested" and not self.flags.hmis_break_glass:
			self._ensure_authority()
		if self.user == frappe.session.user and status_changed and self.status == "Approved" and not self.flags.hmis_break_glass:
			if "System Manager" not in frappe.get_roles():
				frappe.throw(_("You cannot approve your own access request"))

	def _ensure_authority(self):
		if "System Manager" in frappe.get_roles():
			return
		authorities = frappe.get_all(
			"HMIS User Link", filters={"parenttype": "HMIS Company Settings", "parent": self.company}, pluck="user"
		)
		if frappe.session.user not in authorities:
			frappe.throw(_("Only the record authority of {0} can approve or reject access").format(self.company), frappe.PermissionError)

	def on_update(self):
		from hmis.utils.context import clear_user_cache

		clear_user_cache()
