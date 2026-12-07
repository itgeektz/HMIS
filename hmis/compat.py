"""Version shims so one code base runs on Frappe v14, v15, v16 and v17.

Rules followed throughout the app:
* only APIs present in all four majors are used directly
  (frappe.get_doc / get_all / db.get_value / qb / enqueue / publish_realtime ...);
* anything that moved or was renamed is imported here with a fallback;
* hook functions accept ``**kwargs`` because newer majors pass extra
  arguments (``debug``, ``doctype``) to permission hooks;
* Python syntax stays 3.10 compatible (v14 minimum).
"""

from __future__ import annotations

import frappe

try:
	FRAPPE_MAJOR = int(str(frappe.__version__).split(".")[0])
except (ValueError, AttributeError):  # develop builds may report odd strings
	FRAPPE_MAJOR = 17


def is_v(major: int) -> bool:
	return FRAPPE_MAJOR == major


# --------------------------------------------------------------------------- tests
def get_test_base():
	"""``IntegrationTestCase`` (v15.40+/v16+) or ``FrappeTestCase`` (v14/v15)."""
	try:
		from frappe.tests import IntegrationTestCase  # v16+

		return IntegrationTestCase
	except ImportError:
		pass
	try:
		from frappe.tests.utils import FrappeTestCase  # v14 / v15

		return FrappeTestCase
	except ImportError:  # pragma: no cover - very old
		import unittest

		return unittest.TestCase


# --------------------------------------------------------------------------- rate limiting
def rate_limit(limit: int = 10, seconds: int = 60):
	"""Decorator; becomes a no-op where the limiter is unavailable or in tests."""
	try:
		from frappe.rate_limiter import rate_limit as _rl

		def deco(fn):
			limited = _rl(limit=limit, seconds=seconds)(fn)

			def wrapper(*args, **kwargs):
				if getattr(frappe.flags, "in_test", False):
					return fn(*args, **kwargs)
				return limited(*args, **kwargs)

			wrapper.__name__ = fn.__name__
			wrapper.__doc__ = fn.__doc__
			wrapper.__wrapped__ = fn
			return wrapper

		return deco
	except ImportError:  # pragma: no cover
		return lambda fn: fn


# --------------------------------------------------------------------------- schema helpers
def doctype_exists(doctype: str) -> bool:
	return bool(doctype) and bool(frappe.db.exists("DocType", doctype))


def has_field(doctype: str, fieldname: str) -> bool:
	if not (doctype and fieldname) or not doctype_exists(doctype):
		return False
	if fieldname in ("name", "owner", "creation", "modified", "docstatus"):
		return True
	return frappe.get_meta(doctype).has_field(fieldname)


def first_field(doctype: str, *candidates: str):
	for c in candidates:
		if has_field(doctype, c):
			return c
	return None


def get_password(doctype: str, name: str, fieldname: str):
	from frappe.utils.password import get_decrypted_password

	return get_decrypted_password(doctype, name, fieldname, raise_exception=False)


def set_password(doctype: str, name: str, fieldname: str, value: str | None):
	"""Store a Password field outside a save (db_set would keep it in clear text)."""
	from frappe.utils.password import remove_encrypted_password, set_encrypted_password

	if value:
		set_encrypted_password(doctype, name, value, fieldname)
		frappe.db.set_value(doctype, name, fieldname, "*" * len(value), update_modified=False)
	else:
		remove_encrypted_password(doctype, name, fieldname)
		frappe.db.set_value(doctype, name, fieldname, None, update_modified=False)


def get_roles(user: str | None = None):
	return set(frappe.get_roles(user or frappe.session.user))


def now_datetime():
	from frappe.utils import now_datetime as _now

	return _now()


def request_ip():
	try:
		return getattr(frappe.local, "request_ip", None)
	except Exception:
		return None
