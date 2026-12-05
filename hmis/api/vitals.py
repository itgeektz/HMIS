"""Live NEWS2 / flag preview for the nursing form."""

from __future__ import annotations

import frappe

from hmis.events.vital_signs import evaluate


@frappe.whitelist(methods=["POST"])
def preview(doc):
	frappe.has_permission("Vital Signs", "create", throw=True)
	vs = frappe.get_doc(frappe.parse_json(doc))
	age, score, flags = evaluate(vs)
	return {
		"age": age,
		"news2": None if not score else {"score": score.score, "risk": score.risk, "response": score.response, "complete": score.complete, "components": score.components},
		"flags": [vars(f) for f in flags],
	}


@frappe.whitelist()
def trend(patient, limit=30):
	"""Vitals series for charts (access-filtered through the EMR)."""
	from hmis.api.emr import get_patient_emr

	data = get_patient_emr(patient)
	return list(reversed(data["vitals"][: int(limit)]))
