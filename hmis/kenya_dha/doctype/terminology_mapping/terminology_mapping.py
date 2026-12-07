# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime


class TerminologyMapping(Document):
	def validate(self):
		from hmis.dha.terminology import validate

		if self.reference_doctype and self.local_item:
			meta = frappe.get_meta(self.reference_doctype)
			field = "item_name" if self.reference_doctype == "Item" else (meta.title_field or "name")
			self.local_name = frappe.db.get_value(self.reference_doctype, self.local_item, field) or self.local_item
		if self.is_new() or not self.mapped_by:
			self.mapped_by = frappe.session.user
		before = self.get_doc_before_save()
		if self.status == "Approved" and (not before or before.status != "Approved"):
			self.reviewed_by, self.reviewed_on = frappe.session.user, now_datetime()
		if before and before.status == "Approved" and self.status == "Approved" and (before.code != self.code or before.rule != self.rule):
			# a changed approved mapping goes back for review
			self.status, self.reviewed_by, self.reviewed_on = "Draft", None, None
		if self.code:
			self.code = self.code.strip().upper() if self.code_system != "LOINC" else self.code.strip()
		errs = validate(self)
		if errs:
			frappe.throw("<br>".join(errs), title=_("Mapping not valid"))
		dup = frappe.db.exists("Terminology Mapping", {
			"name": ("!=", self.name), "reference_doctype": self.reference_doctype, "local_item": self.local_item,
			"code_system": self.code_system, "setting": self.setting or "Both", "scheme": self.scheme or "Any", "status": ("!=", "Retired")})
		if dup:
			frappe.throw(_("{0} already has a {1} mapping for this setting/scheme ({2})").format(self.local_item, self.code_system, dup))
