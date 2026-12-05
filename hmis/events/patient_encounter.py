"""Doctor encounter: ICD-11 diagnoses, order safety/payer checks, visit progress."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import cint

from hmis.engine import icd11
from hmis.utils.context import sensitive_prefixes, settings
from hmis.utils.orders import apply_results, run_checks, visit_for


def _validate_icd11(doc):
	rows = doc.get("hmis_icd11_diagnoses") or []
	primaries = 0
	for row in rows:
		try:
			parsed = icd11.parse(row.icd11_code)
		except icd11.ICD11Error as e:
			frappe.throw(_("Row {0}: {1}").format(row.idx, str(e)), title=_("Invalid ICD-11 code"))
		row.icd11_code = parsed.raw
		row.chapter = f"{parsed.chapter} - {parsed.chapter_title}"
		if not row.diagnosis_title:
			row.diagnosis_title = frappe.db.get_value("Medical Code", {"code": parsed.stem}, "description") or ""
		primaries += cint(row.is_primary)
	if rows and primaries == 0:
		rows[0].is_primary = 1
	elif primaries > 1:
		frappe.throw(_("Only one ICD-11 diagnosis can be primary"))

	codes = [r.icd11_code for r in rows]
	if doc.meta.has_field("hmis_restricted") and icd11.any_matches(codes, sensitive_prefixes()):
		doc.hmis_restricted = 1


def validate(doc, method=None):
	_validate_icd11(doc)
	visit = visit_for(doc)
	if visit and doc.meta.has_field("hmis_visit") and not doc.hmis_visit:
		doc.hmis_visit = visit.name
	if getattr(doc.flags, "hmis_skip_checks", False):
		return
	result = run_checks(doc)
	apply_results(doc, result)
	doc.flags.hmis_check_result = result
	warnings = [(line, i) for line in result.lines for i in line.issues if i.severity in ("warn", "block")]
	if warnings and not getattr(frappe.flags, "in_test", False):
		frappe.msgprint(
			"<br>".join(f"<b>{line.item_code}</b>: {i.message}" for line, i in warnings[:15]),
			title=_("Order checks"),
			indicator="orange",
		)


def before_submit(doc, method=None):
	s = settings()
	if cint(s.require_icd11_on_submit) and not any(r.is_primary for r in (doc.get("hmis_icd11_diagnoses") or [])):
		frappe.throw(_("Add at least one ICD-11 diagnosis before submitting the encounter"), title=_("Diagnosis required"))
	result = getattr(doc.flags, "hmis_check_result", None) or run_checks(doc)
	blocking = result.blocking
	if blocking:
		msgs = "".join(
			f"<li><b>{line.item_code}</b>: " + "; ".join(i.message for i in line.issues if i.severity == "block") + "</li>"
			for line in blocking
		)
		frappe.throw(
			_("Resolve these orders or enter an override reason on the row:") + f"<ul>{msgs}</ul>",
			title=_("Orders blocked"),
		)


def on_submit(doc, method=None):
	visit = visit_for(doc)
	if not visit:
		return
	has_orders = any(
		doc.get(t) for t in ("drug_prescription", "lab_test_prescription", "procedure_prescription", "radiology_procedure_prescription", "therapies")
		if doc.meta.has_field(t)
	)
	visit.encounter = doc.name
	visit.status = "Orders Pending" if has_orders else "Completed"
	if cint(doc.get("hmis_restricted")):
		visit.restricted = 1
	visit.flags.ignore_permissions = True
	visit.save()
	if visit.queue_token:
		from hmis.api.token import set_token_status

		set_token_status(visit.queue_token, "Completed", silent=True)


def on_cancel(doc, method=None):
	visit = visit_for(doc)
	if visit and visit.encounter == doc.name:
		visit.status = "In Consultation"
		visit.flags.ignore_permissions = True
		visit.save()
