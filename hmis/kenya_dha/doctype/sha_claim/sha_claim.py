# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class SHAClaim(Document):
	def validate(self):
		active_per_diem = [r for r in self.interventions if r.active and r.kind == "per_diem"]
		if len(active_per_diem) > 1:
			frappe.throw(_("A claim cannot carry more than one active per-diem intervention"))
		self.total_claimed = sum(flt(r.qty) * flt(r.unit_price) for r in self.lines if not r.included_in)
		if self.status in ("Submitted", "Approved", "Paid") and self.get_doc_before_save():
			before = self.get_doc_before_save()
			if len(self.lines) > len(before.lines):
				frappe.throw(_("Lines cannot be added after submission"))
		if self.status == "Sent Back" or (self.get_doc_before_save() and self.get_doc_before_save().status == "Sent Back"):
			from hmis.dha.service import check_resubmission

			bad = [f for f in check_resubmission(self.name) if f["severity"] == "block"] if not self.is_new() else []
			if bad:
				frappe.throw("<br>".join(f["message"] for f in bad), title=_("Resubmission rules"))
		self.scrub_html = None

	def onload(self):
		try:
			self.set_onload("scrub", json.loads(self.scrub_result or "{}"))
		except ValueError:
			pass
