"""Kenya DHA workflows. Two tracks run side by side on a visit, each with its
own consent and token (DHA docs never say one OTP covers both):

  SHA eClaims : verify (CR) -> eligibility -> claim OTP -> /claims/visit ->
                preauth(s) -> lines -> preview -> discharge OTP -> submit/discharge
  SHR / HIE   : SHR consent -> OTP -> verify -> (clinical care) -> bundle on
                sign-off (24h) -> close SHR visit at checkout

Every public function checks its feature switch and degrades to a recorded,
reconcilable state when DHA is down, never blocking emergency care.
"""

from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, flt, get_datetime, getdate, now_datetime

from hmis import compat
from hmis.dha.client import DHAError, Queued, call
from hmis.dha.settings import allowed_pairs, deadlines, dha, lines, on
from hmis.engine import claim_scrubber as CS
from hmis.engine import dha_rules as R
from hmis.engine import fraud as FR


def _require(feature, label):
	if not on(feature):
		frappe.throw(_("{0} is switched off in DHA Settings").format(label))


def _visit(name):
	return frappe.get_doc("Patient Visit", name) if isinstance(name, str) else name


def _password(doctype, name, field):
	return compat.get_password(doctype, name, field)


# ============================================================================ interventions
def intervention(code) -> R.Intervention:
	d = frappe.get_cached_doc("SHA Intervention", code)
	return R.Intervention(
		code=d.code, name=d.intervention_name or "", access_point=d.access_point or "OP and IP",
		levels={cint(x) for x in lines(d.levels) if str(x).isdigit()}, schemes=set(lines(d.schemes)),
		payment=d.payment or "", kind=d.kind or "fee", tariff=flt(d.tariff),
		needs_preauth=bool(d.needs_preauth), needs_manual_preauth_approval=bool(d.needs_manual_preauth_approval),
		requires_surgical_preauth=bool(d.requires_surgical_preauth), needs_doctor_authorization=bool(d.needs_doctor_authorization),
		required_doc_types=set(lines(d.required_doc_types)), diagnosis_prefixes=lines(d.diagnosis_list),
		min_age=d.min_age or None, max_age=d.max_age or None, gender=d.gender or None,
		global_nights=cint(d.global_nights), critical_care=bool(d.critical_care), emergency=bool(d.emergency),
		package_items=set(lines(d.package_items)),
	)


def sync_interventions(cr_id=None):
	"""Refresh the local SHA intervention master from the benefits API."""
	_require("feature_eligibility", "SHA eligibility")
	res = call("GET", "/patients/benefits/interventions", params={"cr_id": cr_id} if cr_id else {}, operation="benefits.interventions")
	n = 0
	for r in res.get("interventions") or []:
		name = r.get("code")
		doc = frappe.get_doc("SHA Intervention", name) if frappe.db.exists("SHA Intervention", name) else frappe.new_doc("SHA Intervention")
		doc.update({
			"code": name, "intervention_name": r.get("name") or doc.get("intervention_name"),
			"access_point": r.get("accessPoint") or doc.get("access_point") or "OP and IP",
			"tariff": flt(r.get("tariff")) or doc.get("tariff"),
			"needs_preauth": cint(r.get("needsPreauth")), "needs_manual_preauth_approval": cint(r.get("needsManualPreauthApproval")),
			"required_doc_types": "\n".join(r.get("requiredPreauthDocumentTypes") or []) or doc.get("required_doc_types"),
			"last_synced": now_datetime(),
		})
		doc.flags.ignore_permissions = True
		doc.save()
		n += 1
	return n


# ============================================================================ registries
def verify_client(patient, id_type="National ID", id_number=None, visit=None):
	"""Client Registry lookup. Offline: register locally as 'unverified' and
	leave a reconciliation task — never stop a patient being seen."""
	_require("feature_client_registry", "Client Registry")
	p = frappe.get_doc("Patient", patient)
	id_number = id_number or p.get("hmis_id_number")
	if not id_number:
		frappe.throw(_("Enter the patient's identification number"))
	try:
		res = call("GET", "/patients", params={"identification_number": id_number, "identification_type": id_type}, operation="cr.lookup", ref=("Patient", patient))
	except DHAError as e:
		if e.retryable:
			_reconcile_task(patient, "Client Registry unavailable: verify when DHA is back")
			return {"verified": False, "offline": True, "message": str(e)}
		raise
	p.db_set({"hmis_cr_id": res.get("cr_id"), "hmis_id_type": id_type, "hmis_id_number": id_number,
		"hmis_cr_verified_on": now_datetime(), "hmis_deceased": 0 if res.get("is_alive", True) else 1})
	if visit:
		frappe.db.set_value("Patient Visit", visit, {"cr_id": res.get("cr_id"), "cr_verified": 1})
	return {"verified": True, "cr_id": res.get("cr_id"), "is_alive": res.get("is_alive", True), "registry": res}


def _reconcile_task(patient, text):
	for u in frappe.get_all("Has Role", filters={"role": "HMIS Front Desk", "parenttype": "User"}, pluck="parent", distinct=True)[:5]:
		frappe.get_doc({"doctype": "ToDo", "allocated_to": u, "reference_type": "Patient", "reference_name": patient, "description": text}).insert(ignore_permissions=True)


def verify_practitioner(practitioner):
	_require("feature_practitioner_check", "Health Worker Registry check")
	d = frappe.get_doc("Healthcare Practitioner", practitioner)
	cadre = d.get("hmis_cadre") or "Doctor"
	reg_code, _full = R.regulator_for(cadre)
	# the cadre decides the council (a clinical officer is COC even if the doctor
	# default was stored before); hmis_regulator is only a fallback without a cadre
	regulator = reg_code if d.get("hmis_cadre") else (d.get("hmis_regulator") or reg_code)
	number = d.get("hmis_registration_number")
	if not number:
		frappe.throw(_("Set the registration number on {0}").format(practitioner))
	try:
		res = call("GET", "/professionals", params={"identification_number": number, "identification_type": "registration_number", "regulator": regulator},
			operation="hwr.lookup", ref=("Healthcare Practitioner", practitioner))
		active = (res.get("licence_status") or "").upper() == "ACTIVE"
	except DHAError as e:
		if e.retryable and d.get("hmis_hwr_verified_on") and (now_datetime() - get_datetime(d.hmis_hwr_verified_on)).total_seconds() < 86400:
			return {"active": bool(d.get("hmis_licence_active")), "cached": True}
		if e.status == 400 and "membership" in str(e).lower():
			frappe.throw(_("{0} has no {1} registration for {2}. Check the cadre/regulator (e.g. clinical officers are COC).").format(number, regulator, practitioner))
		raise
	d.db_set({"hmis_regulator": regulator, "hmis_licence_active": 1 if active else 0, "hmis_hwr_verified_on": now_datetime()})
	return {"active": active, "regulator": regulator}


# ============================================================================ eligibility
def check_eligibility(visit):
	_require("feature_eligibility", "SHA eligibility")
	v = _visit(visit)
	if not v.cr_id:
		frappe.throw(_("Verify the patient in the Client Registry first"))
	try:
		res = call("GET", "/patients/eligibility", params={"cr_id": v.cr_id}, operation="eligibility", ref=("Patient Visit", v.name))
	except DHAError as e:
		if e.retryable:
			v.db_set({"sha_eligibility": "Pending"})
			return {"eligibility": "Pending", "offline": True}
		raise
	alive = res.get("isAlive", True)
	if not alive:
		frappe.db.set_value("Patient", v.patient, "hmis_deceased", 1)
	status = "Eligible" if res.get("eligible") else "Not Eligible"
	scheme = next((s.get("scheme") for s in res.get("schemes") or [] if (s.get("status") or "").upper() == "ACTIVE"), None)
	v.db_set({"sha_eligibility": status, "sha_scheme": scheme, "eligibility_json": json.dumps(res)})
	return {"eligibility": status, "scheme": scheme, "is_alive": alive, "message": res.get("message")}


# ============================================================================ claim consent / visit
def request_claim_otp(visit, purpose="visit"):
	_require("feature_claim_consent", "Claim consent")
	v = _visit(visit)
	path = "/claims/otp/discharge" if purpose == "discharge" else "/claims/otp"
	return call("POST", path, body={"cr_id": v.cr_id, "purpose": purpose}, operation=f"claims.otp.{purpose}", ref=("Patient Visit", v.name))


def _guard_alive(patient, action):
	if cint(frappe.db.get_value("Patient", patient, "hmis_deceased")):
		f = R.deceased_block(False, action)
		if f:
			frappe.throw(f.message)


def start_claim(visit, intervention_code, otp=None, otp_ref=None, auth_guid=None, authorization_token=None):
	"""Opens the SHA claim (POST /claims/visit) and stores the consent token."""
	_require("feature_eclaims", "SHA eClaims")
	v = _visit(visit)
	_guard_alive(v.patient, "NEW_CLAIM")
	if v.sha_claim and frappe.db.get_value("SHA Claim", v.sha_claim, "status") not in ("Cancelled", "Rejected"):
		frappe.throw(_("Visit already has SHA claim {0}").format(v.sha_claim))
	iv = intervention(intervention_code)
	service_type = v.service_type or R.OP
	issues = [f for f in R.check_intervention_fit(iv, service_type, cint(dha().facility_level) or None, v.sha_scheme, _age(v.patient), frappe.db.get_value("Patient", v.patient, "sex")) if f.severity == "block" and f.code != "DIAGNOSIS_LIST"]
	if issues:
		frappe.throw("<br>".join(f.message for f in issues), title=_("Intervention not allowed for this visit"))
	res = call("POST", "/claims/visit", body={"cr_id": v.cr_id, "service_type": service_type, "intervention_code": intervention_code,
		"otp": otp, "otp_ref": otp_ref, "auth_guid": auth_guid, "authorization_token": authorization_token},
		operation="claims.visit", ref=("Patient Visit", v.name))
	claim = _new_claim(v, "INPATIENT" if service_type == R.IP else "OUTPATIENT", res, iv)
	return {"claim": claim.name, "status": claim.status}


def _new_claim(v, claim_type, res, iv, presentation=None):
	now = now_datetime()
	claim = frappe.get_doc({
		"doctype": "SHA Claim", "visit": v.name, "patient": v.patient, "company": v.company, "claim_type": claim_type,
		"scheme": "ECCIF" if claim_type == "EMERGENCY" else (v.sha_scheme or "UHC"), "status": "Open",
		"sha_claim_id": res.get("claim_id"), "consent_token": res.get("consent_token"), "consent_obtained_on": now,
		"doctor": v.practitioner, "presentation_time": presentation,
		"interventions": [{"sha_code": iv.code, "kind": iv.kind, "started": now, "action": "OPEN", "active": 1,
			"global_until": add_to_date(now, days=iv.global_nights) if iv.global_nights else None}],
	})
	if claim_type == "EMERGENCY":
		claim.deadline = R.claim_deadline(now, presentation or now, deadlines())
		claim.beneficiary_identified = 1 if v.cr_id else 0
	claim.flags.ignore_permissions = True
	claim.insert()
	v.db_set({"sha_claim": claim.name, "claim_consent": 1})
	return claim


def open_emergency_claim(visit, intervention_code, mode_of_arrival=None, brought_by=None):
	"""ECCIF: no eligibility, no CR, no OTP required. Treat first."""
	_require("feature_emergency_eccif", "ECCIF emergency claims")
	v = _visit(visit)
	presentation = get_datetime(v.presentation_time) if v.presentation_time else now_datetime()
	iv = intervention(intervention_code)
	res = call("POST", "/claims/emergency", body={"intervention_code": intervention_code, "beneficiary_cr_id": v.cr_id,
		"mode_of_arrival": mode_of_arrival, "brought_by": brought_by, "presentation_time": str(presentation),
		"doctor": _doctor_payload(v.practitioner)}, operation="claims.emergency", ref=("Patient Visit", v.name),
		queue_on_failure=True, kind="emergency_claim", deadline=R.claim_deadline(presentation, presentation, deadlines()))
	if isinstance(res, Queued):
		v.db_set({"emergency": 1})
		return {"queued": True, "outbox": res["outbox"]}
	claim = _new_claim(v, "EMERGENCY", res, iv, presentation)
	v.db_set({"emergency": 1})
	return {"claim": claim.name, "deadline": str(claim.deadline)}


def _doctor_payload(practitioner):
	if not practitioner:
		return None
	d = frappe.get_cached_doc("Healthcare Practitioner", practitioner)
	reg, _full = R.regulator_for(d.get("hmis_cadre") or "Doctor")
	return {"identification_number": d.get("hmis_registration_number"), "regulation_body": d.get("hmis_regulator") or reg, "name": d.practitioner_name}


def _age(patient):
	from hmis.utils.context import patient_age_years

	return patient_age_years(patient)


# ============================================================================ SHR consent
def start_shr_consent(visit, emergency=False):
	_require("feature_shr", "Shared Health Record")
	v = _visit(visit)
	if not v.cr_id and not emergency:
		frappe.throw(_("Verify the patient in the Client Registry first"))
	body = {"cr_id": v.cr_id, "facility": dha().facility_code, "visit_type": "IP" if v.service_type == R.IP else "OP",
		"practitioner": _doctor_payload(v.practitioner) or {"name": "unassigned"}, "requested_by": frappe.session.user, "emergency": 1 if emergency else 0}
	res = call("POST", "/shr/consents", body=body, operation="shr.consent", ref=("Patient Visit", v.name))
	if res.get("visit_id"):
		_store_shr(v, res)
	return res


def verify_shr_consent(visit, consent_id, otp):
	_require("feature_shr", "Shared Health Record")
	v = _visit(visit)
	res = call("POST", f"/shr/consents/{consent_id}/verify", body={"otp": otp}, operation="shr.verify", ref=("Patient Visit", v.name))
	_store_shr(v, res)
	return {"visit_id": res.get("visit_id")}


def _store_shr(v, res):
	v.db_set({"shr_visit_id": res.get("visit_id"), "shr_consent": 1})
	compat.set_password("Patient Visit", v.name, "shr_consent_token", res.get("consent_token"))


# ============================================================================ preauth
def submit_preauth(preauth, otp=None, otp_ref=None):
	_require("feature_preauth", "SHA preauthorisation")
	pa = frappe.get_doc("SHA Preauth", preauth)
	if pa.status not in ("Draft", "Queued"):
		frappe.throw(_("Preauth is already {0}").format(pa.status))
	iv = intervention(pa.intervention)
	admitted = bool(pa.visit and frappe.db.get_value("Patient Visit", pa.visit, "service_type") == R.IP and frappe.db.get_value("Patient Visit", pa.visit, "sha_claim"))
	route = R.preauth_route(iv, admitted_now=admitted and iv.needs_manual_preauth_approval, service_type=pa.service_type)
	pa.route = route.route
	cr_id = frappe.db.get_value("Patient", pa.patient, "hmis_cr_id")
	if route.route == R.ROUTE_ELECTIVE:
		if not otp:
			frappe.throw(_("Elective preauth: request the patient's OTP for pre-visit authorisation and enter it"))
		auth = call("POST", "/claims/authorize", body={"cr_id": cr_id, "otp": otp, "otp_ref": otp_ref, "service_type": pa.service_type}, operation="claims.authorize", ref=("SHA Preauth", pa.name))
		token = auth.get("consent_token")
	else:
		claim = frappe.db.get_value("Patient Visit", pa.visit, "sha_claim") if pa.visit else None
		if not claim:
			frappe.throw(_("Open the SHA claim for this visit before a normal preauth"))
		token = _password("SHA Claim", claim, "consent_token")
	missing = route.required_docs - {a.doc_type for a in pa.attachments if a.file or a.source == "Auto"}
	if missing:
		frappe.throw(_("Attach required documents: {0}").format(", ".join(sorted(missing))))
	doctor = _doctor_payload(pa.doctor)
	pa.doctor_regulator = (doctor or {}).get("regulation_body")
	body = {
		"consent_token": token, "intervention_code": pa.intervention, "service_type": pa.service_type,
		"expected_service_start_date": str(pa.expected_service_date), "chief_complaint": pa.chief_complaint,
		"clinical_indications": pa.clinical_indications, "anaesthesia_type": pa.anaesthesia_type,
		"diagnoses": [{"code": d.icd11_code, "display": d.diagnosis_title} for d in pa.diagnoses],
		"items": [{"item_code": i.item_code, "description": i.description, "quantity": i.qty, "unit_price": i.unit_price} for i in pa.items],
		"doctors": [doctor] if doctor else [],
		"attachments": [{"type": a.doc_type} for a in pa.attachments],
		"is_co_insured": cint(pa.is_co_insured), "co_insurance_details": pa.co_insurance_details,
	}
	res = call("POST", "/preauths", body=body, operation="preauth.create", ref=("SHA Preauth", pa.name))
	pa.consent_token = token
	pa.requested_amount = sum(flt(i.qty) * flt(i.unit_price) for i in pa.items)
	_apply_preauth_response(pa, res)
	pa.flags.ignore_permissions = True
	pa.save()
	return {"status": pa.status}


def refresh_preauth(preauth):
	pa = frappe.get_doc("SHA Preauth", preauth)
	token = _password("SHA Preauth", pa.name, "consent_token")
	res = call("GET", "/preauths", params={"consent_token": token, "intervention_code": pa.intervention}, operation="preauth.get", ref=("SHA Preauth", pa.name))
	_apply_preauth_response(pa, res)
	pa.flags.ignore_permissions = True
	pa.save()
	return {"status": pa.status}


PREAUTH_STATUS_MAP = {
	"PENDING_DOCTOR_APPROVAL": "PENDING_DOCTOR_APPROVAL", "ACTIVE": "ACTIVE", "FINALISED": "FINALISED",
	"CLARIFICATION_REQUESTED": "CLARIFICATION_REQUESTED", "CLARIFICATION_AFTER_AUTOMATIC_CHECKS": "CLARIFICATION_REQUESTED",
	"REJECTED": "REJECTED", "CANCELLED": "CANCELLED", "EXPIRED": "EXPIRED",
}


def _apply_preauth_response(pa, res):
	"""Surface every place SHA puts its reasons (notes, item/diagnosis/doctor
	responses, flags, finalize note) so staff see SHA's words, not a status.
	Statuses are mapped strictly: an unknown one is kept as text, never treated
	as success, and raised to the integration owner."""
	raw = (res.get("status") or "").upper()
	unknown = None
	if raw:
		if raw in PREAUTH_STATUS_MAP:
			pa.status = PREAUTH_STATUS_MAP[raw]
		else:
			unknown = raw
			frappe.log_error(title=f"Unknown SHA preauth status {raw}", message=f"{pa.name}: {json.dumps(res, default=str)[:2000]}")
	pa.sha_reference = res.get("id") or pa.sha_reference
	if res.get("finalApprovedAmount") is not None:
		pa.approved_amount = flt(res.get("finalApprovedAmount"))
	if pa.status == "FINALISED" and not pa.valid_until:
		pa.valid_until = add_to_date(now_datetime(), days=deadlines().preauth_validity_days)
	reasons = []
	for n in res.get("preauthNotes") or []:
		reasons.append(f"{n.get('source') or 'SHA'}: {n.get('note')}")
	for it, row in zip(res.get("preauthItems") or [], pa.items):
		row.status, row.response_note = it.get("status"), it.get("responseNote")
		if it.get("responseNote"):
			reasons.append(f"Item {row.description or row.item_code}: {it['responseNote']}")
	for dx, row in zip(res.get("preauthDiagnoses") or [], pa.diagnoses):
		row.status, row.response_note = dx.get("status"), dx.get("responseNote")
		if dx.get("responseNote"):
			reasons.append(f"Diagnosis {row.icd11_code}: {dx['responseNote']}")
	for d in res.get("preauthDoctors") or []:
		if d.get("responseNote") or d.get("notes"):
			reasons.append(f"Doctor: {d.get('responseNote') or d.get('notes')}")
	auth = res.get("authorizationDetails") or {}
	if auth.get("authorizationReason") or auth.get("notes"):
		reasons.append(f"Authorisation: {auth.get('authorizationReason') or auth.get('notes')}")
	if (res.get("responseExtraData") or {}).get("finalizeNote"):
		reasons.append(f"Final: {res['responseExtraData']['finalizeNote']}")
	for f in res.get("preauthFlags") or []:
		reasons.append(f"Flag: {f}")
	if raw and raw != pa.status:
		reasons.insert(0, f"SHA status: {raw}" + (" (not recognised: check with SHA before acting)" if unknown else ""))
	pa.sha_notes = "\n".join(reasons)
	pa.raw_response = json.dumps(res, default=str)[:60000]


def correct_and_resend(preauth):
	"""DHA has no update call: cancel the queried preauth and create a corrected
	draft linked to it (staff fix the fields SHA flagged, then submit)."""
	pa = frappe.get_doc("SHA Preauth", preauth)
	if pa.status not in ("CLARIFICATION_REQUESTED", "ACTIVE", "PENDING_DOCTOR_APPROVAL"):
		frappe.throw(_("Only a preauth awaiting clarification can be corrected (status {0})").format(pa.status))
	token = _password("SHA Preauth", pa.name, "consent_token")
	call("POST", "/preauths/cancel", body={"consent_token": token, "intervention_code": pa.intervention}, operation="preauth.cancel", ref=("SHA Preauth", pa.name))
	pa.db_set("status", "CANCELLED")
	new = frappe.copy_doc(pa)
	new.update({"status": "Draft", "previous_preauth": pa.name, "sha_reference": None, "sha_notes": None, "raw_response": None, "approved_amount": 0, "valid_until": None, "consent_token": None})
	for row in list(new.items) + list(new.diagnoses):
		row.status, row.response_note = None, None
	new.flags.ignore_permissions = True
	new.insert()
	return new.name


def expire_preauths():
	for p in frappe.get_all("SHA Preauth", filters={"status": "FINALISED", "valid_until": ("<", now_datetime())}, fields=["name", "visit", "route"]):
		if p.route == R.ROUTE_ELECTIVE:
			used = p.visit and frappe.db.get_value("Patient Visit", p.visit, "sha_claim")
			if not used:
				frappe.db.set_value("SHA Preauth", p.name, "status", "EXPIRED")


# ============================================================================ interventions on an open claim
def change_intervention(claim, new_code, at=None, bill_from=None):
	"""Ward transfer, ICU, add-on dialysis, emergency surgery: decides switch
	vs add from SHA's combination rules and blocks the real SHIF stops."""
	_require("feature_eclaims", "SHA eClaims")
	c = frappe.get_doc("SHA Claim", claim)
	at = get_datetime(at) if at else now_datetime()
	iv = intervention(new_code)
	active = [R.ActiveIntervention(r.sha_code, r.kind, get_datetime(r.started), get_datetime(r.global_until) if r.global_until else None) for r in c.interventions if r.active]
	decision = R.decide_change(active, iv, at, allowed_pairs(), set(lines(dha().blocked_in_admission)))
	if decision.action == "STOP":
		frappe.throw(decision.reason, title=_("Not allowed by SHA rules"))
	token = _password("SHA Claim", c.name, "consent_token")
	if decision.action == "SWITCH":
		old_row = next(r for r in c.interventions if r.active and r.sha_code == decision.replaces)
		call("POST", "/claims/interventions/switch", body={"consent_token": token, "existing_intervention_code": decision.replaces,
			"new_intervention_code": new_code, "retain_bill_items": True, "bill_from": str(bill_from or old_row.started), "bill_to": str(at)},
			operation="claims.switch", ref=("SHA Claim", c.name))
		old_row.active, old_row.ended = 0, at
	else:
		call("POST", "/claims/interventions", body={"consent_token": token, "intervention_code": new_code}, operation="claims.add_intervention", ref=("SHA Claim", c.name))
	c.append("interventions", {"sha_code": new_code, "kind": iv.kind, "started": at, "action": decision.action, "active": 1,
		"global_until": add_to_date(at, days=iv.global_nights) if iv.global_nights else None})
	update_icu(c)
	c.flags.ignore_permissions = True
	c.save()
	return {"action": decision.action, "replaced": decision.replaces, "reason": decision.reason}


def update_icu(c):
	s = dha()
	days = 0
	for r in c.interventions:
		if r.sha_code and frappe.db.get_value("SHA Intervention", r.sha_code, "critical_care"):
			end = get_datetime(r.ended) if r.ended else now_datetime()
			days += max((end.date() - get_datetime(r.started).date()).days, 0) + (0 if r.ended else 1)
	pre = bool(frappe.db.exists("SHA Preauth", {"visit": c.visit, "status": "FINALISED", "intervention": ("in", [r.sha_code for r in c.interventions if r.active])}))
	st = R.critical_care_status(days, pre, c.scheme or "UHC", cint(s.icu_warn_day) or 10, cint(s.icu_preauth_day) or 13, cint(s.icu_max_days) or 30)
	c.icu_days, c.icu_status = days, st.message if days else ""
	return st


# ============================================================================ claim lines, scrub, review
def sync_lines(claim):
	"""Build claim lines from the visit's orders: SHA code from approved
	mappings (setting + scheme), tariff from the intervention master, package
	inclusion, and service status from the source records."""
	from hmis.dha.terminology import resolve_sha_for_item
	from hmis.utils.orders import build_lines

	c = frappe.get_doc("SHA Claim", claim)
	v = frappe.get_doc("Patient Visit", c.visit)
	setting = "IP" if c.claim_type == "INPATIENT" else "OP"
	packages = {}
	for r in c.interventions:
		if r.active:
			for item in intervention(r.sha_code).package_items:
				packages[item] = r.sha_code
	existing = {(r.source_doctype, r.source_name, r.item_code) for r in c.lines}
	added = 0
	if v.encounter:
		enc = frappe.get_doc("Patient Encounter", v.encounter)
		for ln in build_lines(enc):
			key = ("Patient Encounter", enc.name, ln.item_code)
			if key in existing:
				continue
			res = resolve_sha_for_item(ln.item_code, setting, c.scheme or "UHC")
			tariff = flt(frappe.db.get_value("SHA Intervention", res.code, "tariff")) if res.code else None
			price = flt(frappe.db.get_value("Item Price", {"item_code": ln.item_code, "selling": 1}, "price_list_rate"))
			c.append("lines", {
				"sha_code": res.code, "item_code": ln.item_code, "qty": ln.qty,
				"unit_price": min(price, tariff) if (tariff and price) else (tariff or price),
				"tariff": tariff, "service_date": enc.encounter_date and get_datetime(f"{enc.encounter_date} {enc.get('encounter_time') or '00:00:00'}"),
				"service_status": _service_status(enc, ln), "source_doctype": "Patient Encounter", "source_name": enc.name,
				"included_in": packages.get(ln.item_code) or (res.reason if not res.code and res.reason.startswith("Included") else None),
			})
			added += 1
	c.total_claimed = sum(flt(r.qty) * flt(r.unit_price) for r in c.lines if not r.included_in)
	c.flags.ignore_permissions = True
	c.save()
	return added


def _service_status(enc, ln):
	"""Lab: sample collected but not processed / cancelled lines must leave the claim."""
	if ln.kind == "Lab" and compat.doctype_exists("Lab Test"):
		tests = frappe.get_all("Lab Test", filters={"patient": enc.patient, "creation": (">=", enc.creation)}, fields=["status", "docstatus", "template"])
		for t in tests:
			item = frappe.db.get_value("Lab Test Template", t.template, "item") if t.template else None
			if item == ln.item_code:
				if t.docstatus == 2 or (t.status or "") in ("Rejected", "Cancelled"):
					return "cancelled"
				if t.docstatus == 1 or (t.status or "") in ("Completed", "Approved"):
					return "rendered"
				return "not_processed"
		return "pending"
	return "rendered"


def scrub_claim(claim):
	c = frappe.get_doc("SHA Claim", claim)
	findings = run_scrub(c)
	risk = run_fraud(c) if on("feature_fraud_signals") else None
	c.scrub_result = json.dumps({"findings": [vars(f) for f in findings.findings], "risk": None if not risk else {"score": risk.score, "level": risk.level, "signals": [vars(s) for s in risk.signals]}})
	c.amount_at_risk = findings.amount_at_risk
	if risk:
		c.risk_score, c.risk_level = risk.score, risk.level
		order = {"Low": 0, "Medium": 1, "High": 2}
		if order[risk.level] >= order.get(dha().fraud_review_level or "Medium", 1) and c.review_status != "Approved":
			c.review_status = "Pending Review"
		elif c.review_status not in ("Approved", "Rejected"):
			c.review_status = "Not Required"
	c.flags.ignore_permissions = True
	c.save()
	return {"passed": findings.passed, "blocking": len(findings.blocking), "amount_at_risk": findings.amount_at_risk,
		"risk": None if not risk else risk.level, "review_status": c.review_status}


def run_scrub(c) -> CS.ScrubResult:
	if not on("feature_claim_scrubber"):
		return CS.ScrubResult([])
	CS.set_multi_allowed(lines(dha().multi_allowed_codes))
	v = frappe.get_doc("Patient Visit", c.visit)
	from hmis.utils.orders import encounter_diagnoses

	dx = encounter_diagnoses(frappe.get_doc("Patient Encounter", v.encounter)) if v.encounter else []
	doctors = []
	if c.doctor:
		d = frappe.get_cached_doc("Healthcare Practitioner", c.doctor)
		doctors.append(CS.ScrubDoctor(d.practitioner_name or c.doctor, bool(cint(d.get("hmis_licence_active"))) or not on("feature_practitioner_check"), d.get("hmis_regulator") or "KMPDC"))
	required = set()
	for r in c.interventions:
		if r.active:
			required |= intervention(r.sha_code).required_doc_types
	lines_ = []
	for r in c.lines:
		iv = intervention(r.sha_code) if r.sha_code and frappe.db.exists("SHA Intervention", r.sha_code) else None
		pa = frappe.db.get_value("SHA Preauth", {"visit": c.visit, "intervention": r.sha_code}, "status", order_by="creation desc") if r.sha_code else None
		lines_.append(CS.ScrubLine(r.name or str(r.idx), r.sha_code or r.item_code, flt(r.qty), flt(r.unit_price), flt(r.tariff) or None,
			r.service_status or "rendered", bool(iv and iv.needs_preauth), pa, bool(r.sha_code) or bool(r.included_in) or not on("feature_terminology_enforcement"),
			None if not r.included_in or not str(r.included_in).startswith("SHA") else r.included_in,
			get_datetime(r.service_date) if r.service_date else None))
	return CS.scrub(CS.ClaimDraft(
		claim_type=c.claim_type, lines=lines_, diagnoses=dx, doctors=doctors,
		attachments={a.doc_type for a in c.attachments}, required_docs=required,
		consent_token_valid=bool(_password("SHA Claim", c.name, "consent_token")),
		visit_start=get_datetime(v.creation), visit_end=get_datetime(c.discharge_datetime) if c.discharge_datetime else None,
		is_alive=not cint(frappe.db.get_value("Patient", c.patient, "hmis_deceased")), discharge_reason=c.discharge_reason,
		shr_confirmed=(v.shr_status in ("Confirmed", "Closed")) or not on("feature_shr"),
		deadline=get_datetime(c.deadline) if c.deadline else None, now=now_datetime(),
		beneficiary_identified=bool(cint(c.beneficiary_identified)) if c.claim_type == "EMERGENCY" else True,
		reason_for_unknown_patient=c.reason_for_unknown_patient,
		duplicate_of=_duplicate(c),
		capitation_only=all(intervention(r.sha_code).kind == R.CAPITATION for r in c.interventions if r.active),
	))


def _duplicate(c):
	codes = [r.sha_code for r in c.interventions if r.active]
	other = frappe.db.sql(
		"""select c.name from `tabSHA Claim` c join `tabSHA Claim Intervention` i on i.parent = c.name
		where c.patient=%s and c.name != %s and c.status not in ('Cancelled','Rejected') and i.sha_code in %s
		and date(c.creation) = date(%s) limit 1""",
		(c.patient, c.name, tuple(codes) or ("",), c.creation),
	)
	return other[0][0] if other else None


def run_fraud(c) -> FR.RiskResult:
	v = frappe.get_doc("Patient Visit", c.visit)
	peers = [flt(x) for x in frappe.get_all("SHA Claim", filters={"name": ("!=", c.name), "status": ("not in", ["Cancelled", "Draft"])}, pluck="total_claimed", limit=200)]
	deceased_on = None
	if cint(frappe.db.get_value("Patient", c.patient, "hmis_deceased")) and c.discharge_reason == "DECEASED" and c.discharge_datetime:
		deceased_on = get_datetime(c.discharge_datetime)
	after_death = bool(deceased_on and any(r.service_date and get_datetime(r.service_date) > deceased_on for r in c.lines))
	visits = frappe.db.count("Patient Visit", {"patient": c.patient, "visit_date": (">=", add_to_date(getdate(v.visit_date), days=-7))})
	icu_billed = cint(c.icu_days)
	icu_in_bed = _icu_bed_days(v) if icu_billed else 0
	unbundled = sum(1 for r in c.lines if r.included_in and flt(r.unit_price) > 0)
	no_evidence = sum(1 for r in c.lines if r.service_status in ("not_processed", "pending"))
	return FR.assess(FR.ClaimFacts(
		claim_value=flt(c.total_claimed), clinician_peer_values=peers, patient_visits_window=visits,
		billed_after_death=after_death, lines_without_evidence=no_evidence, unbundled_lines=unbundled,
		icu_days_billed=icu_billed, icu_days_in_bed=icu_in_bed,
		emergency_without_triage=c.claim_type == "EMERGENCY" and not c.stabilisation_time and cint(frappe.db.get_value("HMIS Queue Token", v.queue_token, "triage_level") or 5) > 2,
		tariff_breach_attempts=sum(1 for r in c.lines if r.tariff and flt(r.unit_price) > flt(r.tariff)),
		duplicate_suspect=bool(_duplicate(c)),
	))


def _icu_bed_days(v):
	if not compat.doctype_exists("Inpatient Record"):
		return 0
	ip = frappe.db.get_value("Inpatient Record", {"patient": v.patient, "status": ("in", ["Admitted", "Discharge Scheduled", "Discharged"])}, "name", order_by="creation desc")
	if not ip:
		return 0
	kinds = {m.service_unit_type: m.unit_kind for m in dha().ward_mappings}
	days = 0
	for occ in frappe.get_all("Inpatient Occupancy", filters={"parent": ip}, fields=["service_unit", "check_in", "check_out"]):
		sut = frappe.db.get_value("Healthcare Service Unit", occ.service_unit, "service_unit_type")
		if kinds.get(sut) in ("ICU", "NICU", "PICU"):
			end = get_datetime(occ.check_out) if occ.check_out else now_datetime()
			days += max((end.date() - get_datetime(occ.check_in).date()).days, 0) + 1
	return days


def review_claim(claim, approve, notes=None):
	c = frappe.get_doc("SHA Claim", claim)
	if on("feature_maker_checker") and c.owner == frappe.session.user:
		frappe.throw(_("The person who prepared the claim cannot review it"))
	c.review_status = "Approved" if cint(approve) else "Rejected"
	c.reviewed_by, c.review_notes = frappe.session.user, notes
	c.flags.ignore_permissions = True
	c.save()
	return c.review_status


def preview(claim):
	c = frappe.get_doc("SHA Claim", claim)
	result = scrub_claim(claim)
	c.reload()
	blocking = [f for f in json.loads(c.scrub_result or "{}").get("findings", []) if f["severity"] == "block"]
	overridden = _approved_overrides(c)
	blocking = [f for f in blocking if f["code"] not in overridden]
	if blocking and cint(dha().scrubber_blocks_submission):
		return dict(result, previewed=False, message=_("Fix the blocking findings (or get an approved override) before preview"))
	if c.review_status == "Pending Review":
		return dict(result, previewed=False, message=_("Claim is waiting for review"))
	token = _password("SHA Claim", c.name, "consent_token")
	sent = [r for r in c.lines if not r.sent and not r.included_in and r.sha_code]
	if sent:
		call("POST", "/claims/lines", body={"consent_token": token, "lines": [{"intervention_code": r.sha_code, "item_code": r.item_code, "quantity": r.qty, "unit_price": r.unit_price, "service_date": str(r.service_date or "")} for r in sent]},
			operation="claims.lines", ref=("SHA Claim", c.name))
		for r in sent:
			r.sent = 1
	for a in c.attachments:
		if not a.sent:
			call("POST", "/claims/attachments", body={"consent_token": token, "type": a.doc_type, "file": a.file}, operation="claims.attachment", ref=("SHA Claim", c.name))
			a.sent = 1
	res = call("POST", "/claims/preview", body={"consent_token": token, "doctor": _doctor_payload(c.doctor)}, operation="claims.preview", ref=("SHA Claim", c.name))
	c.previewed, c.status = 1, "Previewed"
	c.flags.ignore_permissions = True
	c.save()
	return dict(result, previewed=True, sha=res)


def _approved_overrides(doc):
	return set(frappe.get_all("DHA Override", filters={"reference_doctype": doc.doctype, "reference_name": doc.name, "status": "Approved"}, pluck="rule_code"))


def submit_claim(claim, otp=None, otp_ref=None, discharge_status="FULL", discharge_reason="NORMAL", discharge_datetime=None):
	c = frappe.get_doc("SHA Claim", claim)
	if not cint(c.previewed):
		frappe.throw(_("Preview the claim first"))
	if c.review_status in ("Pending Review", "Rejected"):
		frappe.throw(_("Claim review is {0}").format(c.review_status))
	c.discharge_reason, c.discharge_datetime = discharge_reason, get_datetime(discharge_datetime) if discharge_datetime else now_datetime()
	if c.claim_type == "INPATIENT":
		adm = min((get_datetime(r.started) for r in c.interventions), default=c.discharge_datetime)
		fs = [f for f in R.discharge_findings(adm, c.discharge_datetime, discharge_reason, {a.doc_type for a in c.attachments}, bool(c.doctor), True, True, discharge_status == "PARTIAL") if f.severity == "block"]
		if fs:
			frappe.throw("<br>".join(f.message for f in fs))
	token = _password("SHA Claim", c.name, "consent_token")
	path = "/claims/discharge" if c.claim_type == "INPATIENT" else "/claims/submit"
	body = {"consent_token": token, "otp": otp, "otp_ref": otp_ref, "discharge_status": discharge_status,
		"discharge_reason": discharge_reason, "discharge_date": str(c.discharge_datetime), "reason_for_unknown_patient": c.reason_for_unknown_patient}
	res = call("POST", path, body=body, operation="claims.submit", ref=("SHA Claim", c.name),
		queue_on_failure=True, kind="emergency_claim" if c.claim_type == "EMERGENCY" else "claim", deadline=c.deadline, idempotency_key=f"submit:{c.name}:{discharge_status}")
	if isinstance(res, Queued):
		c.status = "Previewed"
		c.flags.ignore_permissions = True
		c.save()
		return {"queued": True, "outbox": res["outbox"]}
	c.discharge_status = discharge_status
	c.status = "Partially Discharged" if discharge_status == "PARTIAL" else "Submitted"
	if discharge_status == "PARTIAL":
		c.deadline = add_to_date(now_datetime(), days=deadlines().partial_to_full_days)
	else:
		c.submitted_on = now_datetime()
		c.original_snapshot = json.dumps([{"key": f"{r.sha_code}:{r.service_date}", "amount": flt(r.qty) * flt(r.unit_price)} for r in c.lines])
	c.flags.ignore_permissions = True
	c.save()
	return {"status": c.status, "sha": res}


def check_resubmission(claim):
	c = frappe.get_doc("SHA Claim", claim)
	orig = [R.ClaimLineSnapshot(x["key"], x["amount"]) for x in json.loads(c.original_snapshot or "[]")]
	new = [R.ClaimLineSnapshot(f"{r.sha_code}:{r.service_date}", flt(r.qty) * flt(r.unit_price)) for r in c.lines]
	return [vars(f) for f in R.resubmission_violations(orig, new, [], [])]


# ============================================================================ SHR bundle
def send_shr_bundle(visit, offline=False):
	"""Built automatically on encounter sign-off / discharge summary; queued with
	the 24-hour (or 7-day offline) deadline; confirmed later by read-back."""
	_require("feature_shr", "Shared Health Record")
	from hmis.dha.fhir import visit_data
	from hmis.engine.fhir_kenya import BundleError, build_bundle

	v = _visit(visit)
	end = get_datetime(frappe.db.get_value("Patient Encounter", v.encounter, "modified")) if v.encounter else now_datetime()
	deadline = R.shr_deadline(end, offline, deadlines())
	v.db_set({"shr_deadline": deadline})
	try:
		bundle = build_bundle(visit_data(v))
	except BundleError as e:
		v.db_set({"shr_status": "Failed"})
		frappe.throw(_("SHR bundle cannot be built: {0}").format(e), title=_("Fix the clinical record"))
	token = _password("Patient Visit", v.name, "shr_consent_token")
	if not token:
		v.db_set({"shr_status": "Failed"})
		frappe.throw(_("SHR consent is missing for this visit"))
	from hmis.dha.outbox import enqueue, process

	enqueue("shr.bundle", "POST", "/shr/bundles", {"bundle": bundle, "consent_token": token, "visit_id": v.shr_visit_id},
		("Patient Visit", v.name), "shr_bundle", deadline, f"shr:{v.name}:{bundle['id']}:{len(bundle['entry'])}")
	v.db_set({"shr_status": "Queued"})
	process(limit=5)
	return {"status": frappe.db.get_value("Patient Visit", v.name, "shr_status"), "deadline": str(deadline)}


def close_shr_visit(visit, otp=None, patient_incapable=False):
	_require("feature_shr", "Shared Health Record")
	v = _visit(visit)
	if v.shr_status not in ("Sent", "Confirmed"):
		frappe.throw(_("Send the clinical bundle before closing the SHR visit (a closed visit's consent cannot be refreshed)"))
	res = call("POST", f"/shr/visits/{v.shr_visit_id}/close", body={"otp": otp, "patient_incapable": 1 if patient_incapable else 0},
		operation="shr.close", ref=("Patient Visit", v.name), queue_on_failure=True, kind="shr_close", idempotency_key=f"shrclose:{v.name}")
	if not isinstance(res, Queued):
		v.db_set({"shr_status": "Closed"})
	return res


# ============================================================================ referrals
def pull_referrals():
	if not on("feature_referrals"):
		return 0
	code = dha().facility_code
	try:
		res = call("GET", "/shr/ServiceRequest", params={"performer:Organization": code, "status": "active", "count": 50}, operation="shr.referrals")
	except DHAError:
		return 0
	n = 0
	for e in res.get("entry") or []:
		sr = e.get("resource") or {}
		if not sr.get("id") or frappe.db.exists("DHA Referral", {"service_request_id": sr["id"]}):
			continue
		cr = ((sr.get("subject") or {}).get("identifier") or {}).get("value")
		frappe.get_doc({
			"doctype": "DHA Referral", "service_request_id": sr["id"], "status": "New", "patient_cr_id": cr,
			"patient": frappe.db.get_value("Patient", {"hmis_cr_id": cr}, "name") if cr else None,
			"from_facility": ((sr.get("requester") or {}).get("identifier") or {}).get("value"),
			"reason_code": ((sr.get("reasonCode") or [{}])[0].get("coding") or [{}])[0].get("code"),
			"note": (sr.get("note") or [{}])[0].get("text"), "authored_on": get_datetime(sr.get("authoredOn")) if sr.get("authoredOn") else None,
			"received_on": now_datetime(), "raw": json.dumps(sr)[:20000],
		}).insert(ignore_permissions=True)
		n += 1
	if n:
		frappe.publish_realtime("hmis_dha_referrals", {"new": n}, after_commit=True)
	return n
