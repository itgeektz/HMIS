"""Terminology mappings on masters (Item, Lab Test Template, procedure templates)."""

from __future__ import annotations

import frappe

from hmis.engine import terminology as T


def _to_engine(d) -> T.Mapping:
	return T.Mapping(
		local_item=d.local_item, system=d.code_system, code=d.code or None, relationship=d.relationship or "exact",
		status=d.status, mapped_by=d.mapped_by, reviewed_by=d.reviewed_by, setting=d.setting or "Both", scheme=d.scheme or "Any",
		no_code_reason=d.no_code_reason or None, rule=d.rule or None, unit=d.unit or None, local_name=d.local_name or "",
		allow_fallback=bool(d.allow_fallback),
	)


def mappings_for(item, system=None):
	filters = {"local_item": item, "status": ("!=", "Retired")}
	if system:
		filters["code_system"] = system
	return [_to_engine(frappe._dict(r)) for r in frappe.get_all("Terminology Mapping", filters=filters, fields=["*"])]


def resolve_sha_for_item(item, setting, scheme, facts=None):
	return T.resolve_sha(mappings_for(item, T.SHA), setting, scheme, facts or {})


def code_for(item, system, by_name=False):
	filters = {"code_system": system, "status": "Approved"}
	if by_name:
		filters["local_name"] = item
	else:
		filters["local_item"] = item
	return frappe.db.get_value("Terminology Mapping", filters, "code")


def validate(doc):
	return T.validate_mapping(_to_engine(doc))
