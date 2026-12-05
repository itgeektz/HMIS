"""Live order checks for the encounter form (called as the doctor types)."""

from __future__ import annotations

import frappe

from hmis.utils.orders import apply_results, run_checks


@frappe.whitelist(methods=["POST"])
def check_encounter(doc):
	"""Accepts the unsaved encounter from the form; returns per-row issues and payer."""
	data = frappe.parse_json(doc)
	if data.get("name") and not str(data.get("name")).startswith("new-"):
		frappe.has_permission("Patient Encounter", "read", data["name"], throw=True)
	else:
		frappe.has_permission("Patient Encounter", "create", throw=True)
	enc = frappe.get_doc(data)
	result = run_checks(enc)
	apply_results(enc, result)
	return result.as_dict()
