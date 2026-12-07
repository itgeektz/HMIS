"""FHIR R4 bundles for the Kenya Shared Health Record (Kenya Core IG).

Builds a *collection* Bundle for one visit: Patient, Organization, Practitioner,
Encounter (referencing the SHR visit's EpisodeOfCare) and every clinical
resource referencing that Encounter. System URIs are parameters (from DHA
Settings) so they can follow the IG version DHA certifies against.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional

DEFAULT_SYSTEMS = {
	"national_id": "https://fhir.dha.go.ke/fhir/identifier/nationalid",
	"cr_id": "https://fhir.dha.go.ke/fhir/identifier/cr",
	"phone": "https://fhir.dha.go.ke/fhir/identifier/phonenumber",
	"facility": "https://fhir.dha.go.ke/fhir/identifier/facility-registry",
	"practitioner": "https://fhir.dha.go.ke/fhir/identifier/practitioner-registry",
	"hpt": "https://fhir.dha.go.ke/fhir/CodeSystem/hpt",
	"icd11": "http://id.who.int/icd/release/11/mms",
	"loinc": "http://loinc.org",
	"ucum": "http://unitsofmeasure.org",
	"ichi": "https://icd.who.int/dev11/l-ichi",
}

VITAL_CODES = {
	"temperature": ("8310-5", "Body temperature", "Cel"),
	"pulse": ("8867-4", "Heart rate", "/min"),
	"respiratory_rate": ("9279-1", "Respiratory rate", "/min"),
	"bp_systolic": ("8480-6", "Systolic blood pressure", "mm[Hg]"),
	"bp_diastolic": ("8462-4", "Diastolic blood pressure", "mm[Hg]"),
	"spo2": ("59408-5", "Oxygen saturation by pulse oximetry", "%"),
	"weight": ("29463-7", "Body weight", "kg"),
	"height": ("8302-2", "Body height", "cm"),
	"bmi": ("39156-5", "Body mass index", "kg/m2"),
	"blood_glucose": ("14749-6", "Glucose [Moles/volume] in Serum or Plasma", "mmol/L"),
}

UCUM_FIX = {"G/DL": "g/dL", "MMOL/L": "mmol/L", "MG/DL": "mg/dL", "%": "%", "KG": "kg", "CM": "cm", "MMHG": "mm[Hg]", "BPM": "/min", "C": "Cel"}

GENDER = {"m": "male", "male": "male", "f": "female", "female": "female", "o": "other", "other": "other"}


def ucum(unit: Optional[str]) -> Optional[str]:
	if not unit:
		return None
	return UCUM_FIX.get(unit.strip().upper(), unit.strip())


def fhir_gender(g: Optional[str]) -> str:
	return GENDER.get((g or "").strip().lower(), "unknown")


@dataclass
class VisitData:
	visit_id: str
	episode_of_care_id: Optional[str]  # SHR visit id
	facility_code: str
	facility_name: str
	patient: Dict  # name, given, family, gender, birth_date, national_id, cr_id, phone
	practitioner: Dict  # id, name, registration_number, regulator
	encounter_class: str  # AMB | IMP | EMER
	start: str
	end: Optional[str]
	diagnoses: List[Dict] = field(default_factory=list)  # code, display, primary
	medications: List[Dict] = field(default_factory=list)  # hpt_ge, display, frequency_timing, dose_text, authored
	allergies: List[Dict] = field(default_factory=list)  # hpt_ac, display, criticality
	vitals: Dict[str, float] = field(default_factory=dict)
	vitals_time: Optional[str] = None
	referrals: List[Dict] = field(default_factory=list)  # to_facility_code, reason_code, note
	security_labels: List[str] = field(default_factory=list)  # e.g. restricted (HIV, mental health)


class BundleError(ValueError):
	pass


def _ref(rt, rid):
	return {"reference": f"{rt}/{rid}"}


def build_bundle(v: VisitData, systems: Dict[str, str] = None, profiles: Dict[str, str] = None) -> Dict:
	sy = dict(DEFAULT_SYSTEMS, **(systems or {}))
	pr = profiles or {}
	errors = validate_visit(v)
	if errors:
		raise BundleError("; ".join(errors))
	pid, oid, prid, eid = "patient-" + _slug(v.patient.get("cr_id") or v.visit_id), "org-" + _slug(v.facility_code), "pract-" + _slug(v.practitioner.get("id")), "enc-" + _slug(v.visit_id)
	entries = []

	def add(res):
		meta_profile = pr.get(res["resourceType"])
		if meta_profile:
			res.setdefault("meta", {})["profile"] = [meta_profile]
		if v.security_labels and res["resourceType"] not in ("Organization", "Practitioner"):
			res.setdefault("meta", {})["security"] = [{"system": "http://terminology.hl7.org/CodeSystem/v3-Confidentiality", "code": lab} for lab in v.security_labels]
		entries.append({"fullUrl": f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, res['resourceType'] + '/' + res['id'])}", "resource": res})

	p = v.patient
	idents = []
	if p.get("national_id"):
		idents.append({"system": sy["national_id"], "value": p["national_id"]})
	if p.get("cr_id"):
		idents.append({"system": sy["cr_id"], "value": p["cr_id"]})
	if p.get("phone"):
		idents.append({"system": sy["phone"], "value": p["phone"]})
	add({
		"resourceType": "Patient", "id": pid, "identifier": idents,
		"name": [{"text": p.get("name"), "family": p.get("family"), "given": [x for x in [p.get("given")] if x]}],
		"gender": fhir_gender(p.get("gender")), "birthDate": p.get("birth_date"),
		"telecom": [{"system": "phone", "value": p["phone"]}] if p.get("phone") else [],
	})
	add({"resourceType": "Organization", "id": oid, "identifier": [{"system": sy["facility"], "value": v.facility_code}], "name": v.facility_name})
	pr_ = v.practitioner
	add({"resourceType": "Practitioner", "id": prid, "identifier": [{"system": sy["practitioner"], "value": pr_.get("registration_number") or pr_.get("id")}], "name": [{"text": pr_.get("name")}]})
	enc = {
		"resourceType": "Encounter", "id": eid, "status": "finished" if v.end else "in-progress",
		"class": {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": v.encounter_class},
		"subject": _ref("Patient", pid), "participant": [{"individual": _ref("Practitioner", prid)}],
		"period": {k: x for k, x in (("start", v.start), ("end", v.end)) if x},
		"serviceProvider": _ref("Organization", oid),
	}
	if v.episode_of_care_id:
		enc["episodeOfCare"] = [_ref("EpisodeOfCare", v.episode_of_care_id)]
	add(enc)
	for i, d in enumerate(v.diagnoses):
		add({
			"resourceType": "Condition", "id": f"cond-{_slug(v.visit_id)}-{i + 1}",
			"clinicalStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-clinical", "code": "active"}]},
			"verificationStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-ver-status", "code": "confirmed" if d.get("final") else "provisional"}]},
			"category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/condition-category", "code": "encounter-diagnosis"}]}],
			"code": {"coding": [{"system": sy["icd11"], "code": d["code"], "display": d.get("display")}]},
			"subject": _ref("Patient", pid), "encounter": _ref("Encounter", eid),
		})
	for i, med in enumerate(v.medications):
		add({
			"resourceType": "MedicationRequest", "id": f"medrx-{_slug(v.visit_id)}-{i + 1}", "status": "active", "intent": "order",
			"medicationCodeableConcept": {"coding": [{"system": sy["hpt"], "code": med["hpt_ge"], "display": med.get("display")}]},
			"subject": _ref("Patient", pid), "encounter": _ref("Encounter", eid), "requester": _ref("Practitioner", prid),
			"authoredOn": med.get("authored") or v.start,
			"dosageInstruction": [{"text": med.get("dose_text"), "timing": med.get("frequency_timing") or {}}],
		})
	for i, al in enumerate(v.allergies):
		add({
			"resourceType": "AllergyIntolerance", "id": f"allergy-{_slug(v.visit_id)}-{i + 1}",
			"clinicalStatus": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/allergyintolerance-clinical", "code": "active"}]},
			"code": {"coding": [{"system": sy["hpt"], "code": al["hpt_ac"], "display": al.get("display")}]},
			"criticality": al.get("criticality", "unable-to-assess"),
			"patient": _ref("Patient", pid), "encounter": _ref("Encounter", eid),
		})
	for key, value in v.vitals.items():
		if key not in VITAL_CODES or value in (None, ""):
			continue
		code, display, unit = VITAL_CODES[key]
		add({
			"resourceType": "Observation", "id": f"obs-{_slug(v.visit_id)}-{key}", "status": "final",
			"category": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/observation-category", "code": "vital-signs"}]}],
			"code": {"coding": [{"system": sy["loinc"], "code": code, "display": display}]},
			"subject": _ref("Patient", pid), "encounter": _ref("Encounter", eid), "effectiveDateTime": v.vitals_time or v.start,
			"valueQuantity": {"value": float(value), "unit": unit, "system": sy["ucum"], "code": unit},
		})
	for i, r in enumerate(v.referrals):
		add({
			"resourceType": "ServiceRequest", "id": f"ref-{_slug(v.visit_id)}-{i + 1}", "status": "active", "intent": "order",
			"category": [{"coding": [{"system": "http://snomed.info/sct", "code": "3457005", "display": "Patient referral"}]}],
			"subject": _ref("Patient", pid), "encounter": _ref("Encounter", eid), "requester": _ref("Organization", oid),
			"performer": [{"identifier": {"system": sy["facility"], "value": r["to_facility_code"]}}],
			"reasonCode": [{"coding": [{"system": sy["icd11"], "code": r["reason_code"]}]}] if r.get("reason_code") else [],
			"note": [{"text": r["note"]}] if r.get("note") else [],
		})
	return {"resourceType": "Bundle", "id": f"bundle-{_slug(v.visit_id)}", "type": "collection", "entry": entries}


def validate_visit(v: VisitData) -> List[str]:
	errs = []
	from .dha_rules import normalise_kenyan_phone

	p = v.patient
	if not (p.get("cr_id") or p.get("national_id")):
		errs.append("Patient needs a Client Registry ID or national ID")
	if p.get("phone") and not normalise_kenyan_phone(p["phone"]):
		errs.append(f"Phone {p['phone']} is not a Kenyan mobile (+2547… / +2541…)")
	if fhir_gender(p.get("gender")) == "unknown" and p.get("gender"):
		errs.append(f"Gender '{p['gender']}' must be male, female, other or unknown")
	if not v.facility_code:
		errs.append("Facility Registry code is required (Encounter.serviceProvider)")
	if not (v.practitioner or {}).get("registration_number"):
		errs.append("Practitioner registration number is required")
	from .icd11 import is_valid

	for d in v.diagnoses:
		if not is_valid(d.get("code", "")):
			errs.append(f"{d.get('code')} is not a valid ICD-11 code")
	for med in v.medications:
		if not re.match(r"^GE\d+$", med.get("hpt_ge") or ""):
			errs.append(f"Medication '{med.get('display')}' has no HPT generic (GE) code")
	for al in v.allergies:
		if not re.match(r"^AC\d+$", al.get("hpt_ac") or ""):
			errs.append(f"Allergy '{al.get('display')}' has no HPT active-component (AC) code")
	return errs


def references_resolve(bundle: Dict) -> List[str]:
	"""Every relative reference inside the bundle must point to a contained
	resource (except the SHR EpisodeOfCare, which lives on the server)."""
	have = {f"{e['resource']['resourceType']}/{e['resource']['id']}" for e in bundle.get("entry", [])}
	missing = []

	def walk(o):
		if isinstance(o, dict):
			ref = o.get("reference")
			if isinstance(ref, str) and "/" in ref and not ref.startswith("EpisodeOfCare/") and ref not in have:
				missing.append(ref)
			for x in o.values():
				walk(x)
		elif isinstance(o, list):
			for x in o:
				walk(x)

	walk(bundle)
	return missing


def _slug(s) -> str:
	return re.sub(r"[^A-Za-z0-9\-\.]", "-", str(s or "x"))[:60]
