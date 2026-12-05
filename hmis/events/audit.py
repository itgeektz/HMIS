"""Read audit for protected clinical documents."""

from __future__ import annotations

import frappe
from frappe.utils import cint

from hmis import compat
from hmis.utils import context as C


def log_access(patient, company, action, reference_doctype=None, reference_name=None, rule=None, dedupe_minutes=10):
	"""Insert one Medical Record Access Log row (deduplicated per user/doc window)."""
	user = frappe.session.user
	if user in ("Administrator", "Guest") and action not in ("Break Glass", "Denied"):
		return
	key = f"hmis:audit:{user}:{reference_doctype}:{reference_name}:{action}"
	cache = frappe.cache()
	if dedupe_minutes and cache.get_value(key):
		return
	try:
		frappe.get_doc(
			{
				"doctype": "Medical Record Access Log",
				"user": user,
				"patient": patient,
				"company": company,
				"action": action,
				"reference_doctype": reference_doctype,
				"reference_name": reference_name,
				"access_rule": rule,
				"ip_address": compat.request_ip(),
				"accessed_at": compat.now_datetime(),
			}
		).db_insert()
	except Exception:
		frappe.log_error(title="HMIS access log failed")
		return
	if dedupe_minutes:
		cache.set_value(key, 1, expires_in_sec=dedupe_minutes * 60)


def on_load(doc, method=None):
	if not cint(C.settings().audit_record_views):
		return
	rec = C.record_context(doc)
	if not rec or not rec.patient:
		return
	from hmis.engine.access import decide

	ctx = C.get_user_context(patient=rec.patient)
	decision = decide(ctx, rec, C.get_policy(), compat.now_datetime())
	log_access(rec.patient, rec.company, "Read", doc.doctype, doc.name, decision.rule)
