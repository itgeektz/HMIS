# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint


class HMISFinanceSettings(Document):
	def validate(self):
		from hmis.finance.mpesa import ensure_urls

		ensure_urls(self)
		if cint(self.mpesa_enabled) and not cint(self.mpesa_dry_run) and not (self.mpesa_consumer_key and self.mpesa_shortcode):
			frappe.throw(_("Enter the M-Pesa consumer key and shortcode, or keep Dry Run on"))
		if cint(self.whatsapp_enabled) and not cint(self.whatsapp_dry_run) and not self.wa_phone_number_id:
			frappe.throw(_("Enter the WhatsApp phone number ID, or keep Dry Run on"))
		for mop in ("M-Pesa", "Cheque"):
			if not frappe.db.exists("Mode of Payment", mop):
				frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": mop, "type": "Phone" if mop == "M-Pesa" else "Bank", "enabled": 1}).insert(
					ignore_permissions=True)

	def on_update(self):
		frappe.clear_document_cache(self.doctype, self.name)
