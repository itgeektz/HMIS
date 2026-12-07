# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class SHAPreauth(Document):
	def validate(self):
		if self.status in ("Draft", None):
			if self.intervention:
				req = [x.strip() for x in (frappe.db.get_value("SHA Intervention", self.intervention, "required_doc_types") or "").splitlines() if x.strip()]
				have = {a.doc_type for a in self.attachments}
				for doc in req:
					if doc not in have:
						self.append("attachments", {"doc_type": doc, "source": "Manual" if doc in ("PREAUTH_FORM", "CLAIM_FORM", "BIRTH_NOTIFICATION") else "Auto"})
			for i in self.items:
				if (i.unit_price or 0) <= 0:
					frappe.throw(_("Item row {0}: unit price is required (SHA rejects a preauth without an amount)").format(i.idx))
		if self.doctor and not self.doctor_regulator:
			self.doctor_regulator = frappe.db.get_value("Healthcare Practitioner", self.doctor, "hmis_regulator")
