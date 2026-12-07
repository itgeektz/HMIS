"""Collect a visit's clinical record into engine VisitData for the SHR bundle."""

from __future__ import annotations

import frappe
from frappe.utils import get_datetime

from hmis.dha.settings import dha
from hmis.dha.terminology import code_for
from hmis.engine import dha_rules as R
from hmis.engine.fhir_kenya import VisitData


def _iso(dt):
	return get_datetime(dt).strftime("%Y-%m-%dT%H:%M:%S+03:00") if dt else None


def visit_data(v) -> VisitData:
	p = frappe.get_doc("Patient", v.patient)
	prac = frappe.get_doc("Healthcare Practitioner", v.practitioner) if v.practitioner else None
	enc = frappe.get_doc("Patient Encounter", v.encounter) if v.encounter else None
	diagnoses, meds, labels = [], [], []
	if enc:
		for d in enc.get("hmis_icd11_diagnoses") or []:
			diagnoses.append({"code": d.icd11_code, "display": d.diagnosis_title, "final": d.diagnosis_type == "Final"})
		from hmis.utils.orders import build_lines

		for ln in build_lines(enc):
			if ln.kind != "Drug":
				continue
			row = next((r for r in enc.drug_prescription if f"drug_prescription:{r.idx}" == ln.row_name), None)
			freq = R.FREQUENCIES.get(((row.get("dosage") or "") if row else "").upper())
			meds.append({"hpt_ge": code_for(ln.item_code, "HPT-GE"), "display": frappe.get_cached_value("Item", ln.item_code, "item_name"),
				"dose_text": " ".join(str(x) for x in [row.get("dosage") if row else "", row.get("period") if row else ""] if x),
				"frequency_timing": freq.fhir_timing() if freq else {}, "authored": _iso(enc.creation)})
		if enc.get("hmis_restricted"):
			labels.append("R")
	allergies = [{"hpt_ac": code_for(a.allergen, "HPT-AC", by_name=True) or a.allergen, "display": a.allergen,
		"criticality": "high" if a.severity in ("Severe", "Life-threatening") else "low"} for a in (p.get("hmis_allergies") or []) if a.allergen_type == "Drug"]
	vitals, vtime = {}, None
	if v.vital_signs:
		vs = frappe.get_doc("Vital Signs", v.vital_signs)
		vtime = _iso(f"{vs.signs_date} {vs.signs_time or '00:00:00'}")
		from hmis.engine.vitals import normalise_temperature, to_float

		vitals = {"temperature": normalise_temperature(vs.temperature), "pulse": to_float(vs.pulse), "respiratory_rate": to_float(vs.respiratory_rate),
			"bp_systolic": to_float(vs.bp_systolic), "bp_diastolic": to_float(vs.bp_diastolic), "spo2": vs.get("hmis_spo2"),
			"weight": to_float(vs.weight), "height": (to_float(vs.height) or 0) * (100 if (to_float(vs.height) or 0) < 3 else 1) or None, "bmi": to_float(vs.bmi)}
	referrals = []
	if p.get("hmis_restricted"):
		labels.append("R")
	return VisitData(
		visit_id=v.name, episode_of_care_id=v.shr_visit_id, facility_code=dha().facility_code, facility_name=frappe.get_cached_value("Company", v.company, "company_name"),
		patient={"name": p.patient_name, "given": p.first_name, "family": p.get("last_name"), "gender": p.sex, "birth_date": str(p.dob) if p.dob else None,
			"national_id": p.get("hmis_id_number") if (p.get("hmis_id_type") or "National ID") == "National ID" else None,
			"cr_id": p.get("hmis_cr_id"), "phone": R.normalise_kenyan_phone(p.mobile) if p.get("mobile") else None},
		practitioner={"id": prac.name, "name": prac.practitioner_name, "registration_number": prac.get("hmis_registration_number"), "regulator": prac.get("hmis_regulator")} if prac else {},
		encounter_class="EMER" if v.emergency else ("IMP" if v.service_type == "INPATIENT" else "AMB"),
		start=_iso(v.creation), end=_iso(enc.modified) if enc and enc.docstatus == 1 else None,
		diagnoses=diagnoses, medications=meds, allergies=allergies, vitals={k: x for k, x in vitals.items() if x not in (None, "")},
		vitals_time=vtime, referrals=referrals, security_labels=sorted(set(labels)),
	)
