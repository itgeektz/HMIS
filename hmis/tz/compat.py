"""Small stand-ins for things hms_tz took from other apps."""

import frappe


def console(*args, **kwargs):
	"""csf_tz.console printed debug output to the browser console; log it instead."""
	frappe.logger("hms_tz").debug(" ".join(str(a) for a in args))
