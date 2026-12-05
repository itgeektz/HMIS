"""Nursing vitals: BMI, NEWS2, abnormal flags; advances the visit to the doctor."""

from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import cint, flt

from hmis.engine import vitals as V
from hmis.utils.context import patient_age_years, settings


def _ranges():
	rows = settings().get("vital_ranges") or []
	if not rows:
		return V.DEFAULT_ADULT_RANGES
	return [
		V.VitalRange(r.parameter, flt(r.min_age), flt(r.max_age) or 200, r.low, r.high, r.critical_low, r.critical_high)
		for r in rows
	]


def evaluate(doc):
	age = patient_age_years(doc.patient, doc.get("signs_date"))
	score = V.news2(
		age,
		respiratory_rate=doc.get("respiratory_rate"),
		spo2=doc.get("hmis_spo2"),
		on_oxygen=bool(cint(doc.get("hmis_on_oxygen"))),
		systolic_bp=doc.get("bp_systolic"),
		pulse=doc.get("pulse"),
		consciousness=doc.get("hmis_consciousness") or "Alert",
		temperature=doc.get("temperature"),
	)
	flags = V.flag_vitals(
		{
			"temperature": doc.get("temperature"),
			"pulse": doc.get("pulse"),
			"respiratory_rate": doc.get("respiratory_rate"),
			"bp_systolic": doc.get("bp_systolic"),
			"bp_diastolic": doc.get("bp_diastolic"),
			"spo2": doc.get("hmis_spo2"),
			"blood_glucose": doc.get("hmis_blood_glucose"),
		},
		age or 30,
		_ranges(),
	)
	return age, score, flags


def validate(doc, method=None):
	b = V.bmi(doc.get("height"), doc.get("weight"))
	if b and not doc.get("bmi"):
		doc.bmi = b
	if doc.get("bp_systolic") and doc.get("bp_diastolic") and not doc.get("bp"):
		doc.bp = f"{cint(doc.bp_systolic)}/{cint(doc.bp_diastolic)} mmHg"
	_age, score, flags = evaluate(doc)
	if doc.meta.has_field("hmis_news2_score"):
		doc.hmis_news2_score = score.score if score else 0
		doc.hmis_news2_risk = score.risk if score else ""
	if doc.meta.has_field("hmis_vital_flags"):
		doc.hmis_vital_flags = json.dumps([vars(f) for f in flags]) if flags else ""
	if V.has_critical(flags):
		frappe.msgprint(
			_("Critical vital signs: {0}").format(", ".join(f"{f.parameter} {f.value:g} ({f.level})" for f in flags if f.level.startswith("Critical"))),
			indicator="red",
			alert=True,
		)
	if not doc.get("hmis_visit"):
		doc.hmis_visit = _find_visit(doc)


def _find_visit(doc):
	if doc.get("appointment"):
		name = frappe.db.get_value("Patient Visit", {"appointment": doc.appointment, "docstatus": ("<", 2)}, "name")
		if name:
			return name
	return frappe.db.get_value(
		"Patient Visit",
		{"patient": doc.patient, "status": ("in", ["Registered", "Awaiting Vitals"]), "company": doc.get("company")},
		"name",
		order_by="creation desc",
	)


def on_submit(doc, method=None):
	visit_name = doc.get("hmis_visit")
	if not visit_name:
		return
	visit = frappe.get_doc("Patient Visit", visit_name)
	visit.vital_signs = doc.name
	visit.news2_score = doc.get("hmis_news2_score") or 0
	visit.news2_risk = doc.get("hmis_news2_risk") or ""
	if visit.status in ("Registered", "Awaiting Vitals"):
		visit.status = "Ready for Consultation"
	visit.flags.ignore_permissions = True
	visit.save()
	_advance_token(visit)
	threshold = cint(settings().news2_alert_threshold or 5)
	if cint(visit.news2_score) >= threshold:
		frappe.publish_realtime(
			"hmis_news2_alert",
			{"visit": visit.name, "patient": visit.patient, "score": visit.news2_score, "risk": visit.news2_risk, "department": visit.medical_department},
			after_commit=True,
		)


def _advance_token(visit):
	if visit.queue_token:
		from hmis.api.token import set_token_status

		set_token_status(visit.queue_token, "Ready for Consultation", silent=True)


def on_cancel(doc, method=None):
	if doc.get("hmis_visit"):
		visit = frappe.get_doc("Patient Visit", doc.hmis_visit)
		if visit.vital_signs == doc.name:
			visit.vital_signs = None
			if visit.status == "Ready for Consultation":
				visit.status = "Awaiting Vitals"
			visit.flags.ignore_permissions = True
			visit.save()
