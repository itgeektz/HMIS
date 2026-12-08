"""Cached access to HMIS IP Settings."""

import frappe
from frappe.utils import cint, flt


def ip():
	if getattr(frappe.local, "hmis_ip", None) is None:
		frappe.local.hmis_ip = frappe.get_cached_doc("HMIS IP Settings")
	return frappe.local.hmis_ip


def clear():
	frappe.local.hmis_ip = None


def lines(field):
	return [x.strip() for x in (ip().get(field) or "").splitlines() if x.strip()]


def num(field, default=0.0):
	v = ip().get(field)
	return flt(v) if v not in (None, "") else default


def flag(field):
	return bool(cint(ip().get(field)))
