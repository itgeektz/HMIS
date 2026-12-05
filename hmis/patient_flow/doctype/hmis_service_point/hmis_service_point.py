# Copyright (c) 2026, itgeektz and contributors
# For license information, please see license.txt

import secrets

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt


class HMISServicePoint(Document):
	def validate(self):
		self.token_prefix = (self.token_prefix or "T").strip().upper()
		if self.latitude is not None and not -90 <= flt(self.latitude) <= 90:
			frappe.throw(_("Latitude must be between -90 and 90"))
		if self.longitude is not None and not -180 <= flt(self.longitude) <= 180:
			frappe.throw(_("Longitude must be between -180 and 180"))
		if flt(self.geofence_radius_m) <= 0:
			self.geofence_radius_m = 100
		if (self.active_counters or 0) < 1:
			self.active_counters = 1

	def before_insert(self):
		if not self.qr_secret:
			self.qr_secret = secrets.token_urlsafe(24)
