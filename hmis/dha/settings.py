"""DHA feature switches. Every DHA behaviour checks `on(<feature>)` first, so a
site can run with the integration off, or with only some features on."""

from __future__ import annotations

import frappe
from frappe.utils import cint

from hmis.engine.dha_rules import Deadlines


def dha():
	return frappe.get_cached_doc("DHA Settings")


def enabled() -> bool:
	try:
		return bool(cint(dha().enabled))
	except Exception:
		return False


def on(feature: str) -> bool:
	if not enabled():
		return False
	return bool(cint(dha().get(feature)))


def deadlines() -> Deadlines:
	s = dha()
	return Deadlines(
		claim_submission_days=cint(s.claim_submission_days) or 7,
		emergency_submission_hours=cint(s.emergency_submission_hours) or 24,
		partial_to_full_days=cint(s.partial_to_full_days) or 7,
		preauth_validity_days=cint(s.preauth_validity_days) or 7,
		shr_hours=cint(s.shr_hours) or 24,
		shr_offline_days=cint(s.shr_offline_days) or 7,
	)


def lines(text) -> list:
	return [x.strip() for x in (text or "").replace(",", "\n").splitlines() if x.strip()]


def allowed_pairs() -> set:
	out = set()
	for row in (dha().allowed_combinations or "").splitlines():
		parts = [p.strip() for p in row.split("+") if p.strip()]
		if len(parts) == 2:
			out.add(frozenset(parts))
	return out


def feature_map() -> dict:
	s = dha()
	return {df.fieldname: bool(cint(s.get(df.fieldname))) for df in s.meta.fields if df.fieldname.startswith("feature_")}
