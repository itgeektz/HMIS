"""Local simulation of the DHA HIE middleware (environment = Mock).

Same paths and payload shapes the HMIS adapter uses for UAT/production, kept
in redis per site so a whole visit can be walked through end to end without
credentials. It enforces the rules DHA documents, so a mistake the real HIE
would reject is also rejected here.

Conventions for test/training data:
  OTP 123456 is valid; anything else is rejected.
  National ID 00000000 is not in the Client Registry; 99999999 is deceased;
  11111111 has no active SHA cover.
  Practitioner numbers starting with EXP are inactive; numbers registered under
  a different regulator return "no practitioner membership".
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid

import frappe
from frappe.utils import cint, flt, now_datetime

KEY = "hmis:dha:mock"
OTP = "123456"


class Outage(Exception):
	pass


def _get(k, default=None):
	raw = frappe.cache().hget(KEY, k)
	return json.loads(raw) if raw else default


def _set(k, v):
	frappe.cache().hset(KEY, k, json.dumps(v, default=str))


def reset():
	frappe.cache().delete_value(KEY)


def _id(prefix):
	return f"{prefix}-{uuid.uuid4().hex[:10].upper()}"


def _err(status, message, **extra):
	return status, dict({"message": message, "trace_id": uuid.uuid4().hex}, **extra)


def _cr_for(number):
	return "CR" + hashlib.sha1(str(number).encode()).hexdigest()[:10].upper()


def _iv(code):
	if not code or not frappe.db.exists("SHA Intervention", code):
		return None
	return frappe.get_cached_doc("SHA Intervention", code)


ROUTES = []


def route(method, pattern):
	def deco(fn):
		ROUTES.append((method, re.compile("^" + pattern + "$"), fn))
		return fn

	return deco


def handle(method, path, params, body, headers):
	from hmis.dha.settings import dha

	if cint(dha().mock_outage):
		raise Outage("Mock DHA outage (connection refused)")
	for m, pat, fn in ROUTES:
		mm = pat.match(path)
		if m == method and mm:
			return fn(params=params, body=body, headers=headers, **mm.groupdict())
	return _err(404, f"Unknown endpoint {method} {path}")


# ----------------------------------------------------------------------------- registries
@route("GET", "/patients")
def patients(params, body, headers):
	num = str(params.get("identification_number") or "")
	if not num:
		return _err(400, "identification_number is required")
	if num == "00000000":
		return _err(404, "Client not found in Client Registry")
	return 200, {
		"cr_id": _cr_for(num), "identification_number": num, "identification_type": params.get("identification_type", "National ID"),
		"first_name": "Amina", "last_name": "Hassan", "gender": "female", "date_of_birth": "1990-05-14",
		"phone": "+254712345678", "is_alive": num != "99999999",
	}


@route("GET", "/professionals")
def professionals(params, body, headers):
	num = str(params.get("identification_number") or "")
	reg = (params.get("regulator") or "").upper()
	registry = _get("professionals", {})
	if num in registry:
		holder = registry[num]
	else:
		holder = "COC" if num.isdigit() and len(num) == 7 else "KMPDC"
	if reg and reg not in (holder, {"COC": "CLINICAL OFFICERS COUNCIL"}.get(holder, holder)):
		return _err(400, "failed to fetch practitioner: no practitioner membership returned from health worker registry")
	return 200, {"registration_number": num, "regulator": holder, "licence_status": "INACTIVE" if num.upper().startswith("EXP") else "ACTIVE", "name": "Registered Practitioner"}


@route("GET", "/facilities/search")
def facilities(params, body, headers):
	return 200, {"results": [{"fr_code": params.get("identifier") or "FID-47-105963-0", "name": params.get("name") or "Test Facility", "level": 4}]}


# ----------------------------------------------------------------------------- eligibility
@route("GET", "/patients/eligibility")
def eligibility(params, body, headers):
	cr = params.get("cr_id") or ""
	num = next((n for n in ("00000000", "99999999", "11111111") if _cr_for(n) == cr), None)
	alive = num != "99999999"
	eligible = num != "11111111"
	return 200, {"cr_id": cr, "eligible": eligible, "isAlive": alive,
		"schemes": [{"scheme": "UHC", "status": "ACTIVE" if eligible else "INACTIVE"}],
		"message": None if eligible else "No active SHA contribution"}


@route("GET", "/patients/benefits/interventions")
def interventions(params, body, headers):
	rows = frappe.get_all("SHA Intervention", filters={"enabled": 1}, fields=["code", "intervention_name", "access_point", "tariff", "needs_preauth", "needs_manual_preauth_approval", "required_doc_types"])
	return 200, {"interventions": [{
		"code": r.code, "name": r.intervention_name, "accessPoint": r.access_point, "tariff": r.tariff,
		"needsPreauth": bool(r.needs_preauth), "needsManualPreauthApproval": bool(r.needs_manual_preauth_approval),
		"requiredPreauthDocumentTypes": [x for x in (r.required_doc_types or "").splitlines() if x],
	} for r in rows]}


@route("GET", "/patients/benefits/utilization")
def utilization(params, body, headers):
	return 200, {"inpatient_days_remaining": 170, "household_days_used": 10}


# ----------------------------------------------------------------------------- consent & visits
@route("POST", "/claims/otp")
def claim_otp(params, body, headers):
	ref = _id("OTP")
	_set(f"otp:{ref}", {"cr_id": body.get("cr_id"), "purpose": body.get("purpose", "visit")})
	return 200, {"otp_ref": ref, "sent_to": "+2547****678", "expires_in": 300}


@route("POST", "/claims/otp/discharge")
def discharge_otp(params, body, headers):
	return claim_otp(params, dict(body, purpose="discharge"), headers)


def _check_otp(body):
	if body.get("auth_guid"):
		return None
	if str(body.get("otp")) != OTP:
		return _err(400, "Invalid OTP")
	return None


@route("POST", "/claims/visit")
def claim_visit(params, body, headers):
	bad = _check_otp(body)
	if bad:
		return bad
	for k in ("cr_id", "service_type", "intervention_code"):
		if not body.get(k):
			return _err(400, f"{k} is required")
	iv = _iv(body["intervention_code"])
	if iv and iv.needs_preauth and iv.needs_manual_preauth_approval and not body.get("authorization_token"):
		return _err(400, "Elective intervention requires a pre-visit authorisation (AUTHORIZED_PENDING_VISIT)")
	token = _id("CT")
	claim = {"claim_id": _id("SHA-CLM"), "consent_token": token, "status": "OPEN", "service_type": body["service_type"],
		"interventions": [{"code": body["intervention_code"], "active": True}], "lines": [], "attachments": [], "cr_id": body["cr_id"]}
	_set(f"claim:{token}", claim)
	return 200, {"consent_token": token, "claim_id": claim["claim_id"], "status": "OPEN"}


@route("POST", "/claims/authorize")
def authorize(params, body, headers):
	bad = _check_otp(body)
	if bad:
		return bad
	token = _id("AT")
	_set(f"auth:{token}", {"status": "AUTHORIZED_PENDING_VISIT", "cr_id": body.get("cr_id"), "service_type": body.get("service_type")})
	return 200, {"status": "AUTHORIZED_PENDING_VISIT", "consent_token": token}


@route("POST", "/claims/emergency")
def emergency(params, body, headers):
	if not body.get("intervention_code"):
		return _err(400, "intervention_code is required")
	token = _id("ET")
	claim = {"claim_id": _id("SHA-EMG"), "consent_token": token, "status": "OPEN", "service_type": "EMERGENCY",
		"interventions": [{"code": body["intervention_code"], "active": True}], "lines": [], "attachments": [], "cr_id": body.get("beneficiary_cr_id")}
	_set(f"claim:{token}", claim)
	return 200, {"consent_token": token, "claim_id": claim["claim_id"], "status": "OPEN"}


# ----------------------------------------------------------------------------- preauth
@route("POST", "/preauths")
def create_preauth(params, body, headers):
	token = body.get("consent_token")
	code = body.get("intervention_code")
	iv = _iv(code)
	notes, flags = [], []
	if not (body.get("items") and all(flt(i.get("unit_price")) > 0 for i in body["items"])):
		notes.append("At least one item with a unit price is required")
		flags.append("ITEMS_MISSING")
	if not body.get("diagnoses"):
		notes.append("At least one ICD-11 diagnosis is required")
		flags.append("DIAGNOSIS_MISSING")
	if not body.get("doctors"):
		notes.append("A doctor with a valid licence is required")
		flags.append("DOCTOR_MISSING")
	if code and code.startswith("SHA-09") and len((body.get("clinical_indications") or "").strip()) < 15:
		# SHA reviewers check imaging indications for presence *and* validity
		notes.append("clinical_indications is missing or not sufficient to justify imaging")
		flags.append("CLINICAL_INDICATIONS")
	required = set((iv.required_doc_types or "").split()) if iv else set()
	sent = {a.get("type") for a in body.get("attachments") or []}
	for doc in sorted(required - sent):
		notes.append(f"Missing required document {doc}")
		flags.append("DOCUMENT_MISSING")
	if iv and iv.needs_manual_preauth_approval:
		auth = _get(f"auth:{token}")
		if not auth or auth.get("status") != "AUTHORIZED_PENDING_VISIT":
			return _err(400, "Elective preauth needs a consent token from pre-visit authorisation")
	elif not _get(f"claim:{token}") and not _get(f"auth:{token}"):
		return _err(400, "Unknown or expired consent token")
	pid = _id("PA")
	requested = sum(flt(i.get("unit_price")) * flt(i.get("quantity") or i.get("qty") or 1) for i in body.get("items") or [])
	status = "CLARIFICATION_REQUESTED" if notes else ("PENDING_DOCTOR_APPROVAL" if iv and iv.needs_doctor_authorization else "ACTIVE")
	pa = {"id": pid, "consent_token": token, "intervention_code": code, "status": status, "requested": requested,
		"tariff": flt(iv.tariff) if iv else 0, "preauthNotes": [{"note": n, "source": "AUTOMATIC_CHECK", "organisationName": "SHA"} for n in notes],
		"preauthFlags": flags, "polls": 0,
		"preauthItems": [{"description": i.get("description"), "status": "QUERIED" if "ITEMS_MISSING" in flags else "PENDING", "responseNote": None} for i in body.get("items") or []],
		"preauthDiagnoses": [{"code": d.get("code"), "status": "PENDING"} for d in body.get("diagnoses") or []]}
	_set(f"preauth:{token}:{code}", pa)
	return 200, _preauth_view(pa)


def _preauth_view(pa):
	return {"id": pa["id"], "status": pa["status"], "preauthNotes": pa["preauthNotes"], "preauthFlags": pa["preauthFlags"],
		"preauthItems": pa["preauthItems"], "preauthDiagnoses": pa["preauthDiagnoses"],
		"finalApprovedAmount": pa.get("approved"), "responseExtraData": {"finalizeNote": pa.get("finalize_note")}}


@route("GET", "/preauths")
def get_preauth(params, body, headers):
	key = f"preauth:{params.get('consent_token')}:{params.get('intervention_code')}"
	pa = _get(key)
	if not pa:
		return _err(404, "Preauth not found")
	# each poll advances one step, as SHA's reviewers would
	nxt = {"PENDING_DOCTOR_APPROVAL": "ACTIVE", "ACTIVE": "FINALISED"}.get(pa["status"])
	if nxt:
		pa["status"] = nxt
		if nxt == "FINALISED":
			cap = pa["tariff"] or pa["requested"]
			pa["approved"] = min(pa["requested"], cap) if cap else pa["requested"]
			pa["finalize_note"] = "Approved" if pa["approved"] >= pa["requested"] else f"Approved at tariff {cap:g}"
			for it in pa["preauthItems"]:
				it["status"] = "APPROVED"
			for d in pa["preauthDiagnoses"]:
				d["status"] = "ACCEPTED"
		_set(key, pa)
	return 200, _preauth_view(pa)


@route("POST", "/preauths/cancel")
def cancel_preauth(params, body, headers):
	key = f"preauth:{body.get('consent_token')}:{body.get('intervention_code')}"
	pa = _get(key)
	if not pa:
		return _err(404, "Preauth not found")
	pa["status"] = "CANCELLED"
	_set(key, pa)
	return 200, {"status": "CANCELLED"}


# ----------------------------------------------------------------------------- claims
def _claim(token):
	c = _get(f"claim:{token}")
	return c


@route("POST", "/claims/lines")
def claim_lines(params, body, headers):
	c = _claim(body.get("consent_token"))
	if not c:
		return _err(400, "Unknown or expired consent token")
	for ln in body.get("lines") or []:
		iv = _iv(ln.get("intervention_code"))
		if iv and flt(iv.tariff) and flt(ln.get("unit_price")) > flt(iv.tariff) + 0.005:
			return _err(400, f"Line {ln.get('intervention_code')} unit price {ln.get('unit_price')} exceeds tariff {iv.tariff}")
		if iv and iv.needs_preauth:
			pa = _get(f"preauth:{body.get('consent_token')}:{iv.code}")
			if not pa or pa["status"] != "FINALISED":
				return _err(400, f"{iv.code} requires a FINALISED preauth before billing")
		c["lines"].append(ln)
	_set(f"claim:{body.get('consent_token')}", c)
	return 200, {"lines": len(c["lines"]), "status": c["status"]}


@route("POST", "/claims/attachments")
def claim_attachments(params, body, headers):
	c = _claim(body.get("consent_token"))
	if not c:
		return _err(400, "Unknown or expired consent token")
	c["attachments"].append(body.get("type"))
	_set(f"claim:{body.get('consent_token')}", c)
	return 200, {"attached": body.get("type")}


@route("POST", "/claims/preview")
def claim_preview(params, body, headers):
	c = _claim(body.get("consent_token"))
	if not c:
		return _err(400, "Unknown or expired consent token")
	if not body.get("doctor"):
		return _err(400, "A claim doctor must be attached before preview")
	c["previewed"] = True
	_set(f"claim:{body.get('consent_token')}", c)
	return 200, {"total": sum(flt(x.get("unit_price")) * flt(x.get("quantity") or 1) for x in c["lines"]), "lines": len(c["lines"])}


def _dispatch(body, final_status):
	c = _claim(body.get("consent_token"))
	if not c:
		return _err(400, "Unknown or expired consent token")
	if c["service_type"] != "EMERGENCY":
		bad = _check_otp(body)
		if bad:
			return bad
	if not c.get("previewed"):
		return _err(400, "Run claim preview first")
	status = (body.get("discharge_status") or "FULL").upper()
	if (body.get("discharge_reason") or "").upper() == "DECEASED" and status == "FULL" and "DEATH_NOTICE" not in c["attachments"]:
		return _err(400, "DEATH_NOTICE attachment is required for a deceased patient")
	c["status"] = "PARTIALLY_DISCHARGED" if status == "PARTIAL" else final_status
	_set(f"claim:{body.get('consent_token')}", c)
	return 200, {"status": c["status"], "claim_id": c["claim_id"]}


@route("POST", "/claims/submit")
def claim_submit(params, body, headers):
	return _dispatch(body, "SUBMITTED")


@route("POST", "/claims/discharge")
def claim_discharge(params, body, headers):
	return _dispatch(body, "SUBMITTED")


@route("POST", "/claims/interventions/switch")
def switch(params, body, headers):
	c = _claim(body.get("consent_token"))
	if not c:
		return _err(400, "Unknown or expired consent token")
	old, new = body.get("existing_intervention_code"), body.get("new_intervention_code")
	act = [x for x in c["interventions"] if x["active"] and x["code"] == old]
	if not act:
		return _err(400, f"{old} is not active on this claim")
	niv = _iv(new)
	if niv and niv.needs_manual_preauth_approval:
		return _err(400, "Cannot switch to an elective-preauth intervention")
	act[0]["active"] = False
	c["interventions"].append({"code": new, "active": True})
	_set(f"claim:{body.get('consent_token')}", c)
	return 200, {"status": "SWITCHED", "active": new}


@route("POST", "/claims/interventions")
def add_intervention(params, body, headers):
	c = _claim(body.get("consent_token"))
	if not c:
		return _err(400, "Unknown or expired consent token")
	c["interventions"].append({"code": body.get("intervention_code"), "active": True})
	_set(f"claim:{body.get('consent_token')}", c)
	return 200, {"status": "ADDED"}


# ----------------------------------------------------------------------------- SHR
@route("GET", "/shr/open-visits")
def open_visits(params, body, headers):
	return 200, {"visits": []}


@route("POST", "/shr/consents")
def shr_consent(params, body, headers):
	for k in ("cr_id", "facility", "visit_type", "practitioner", "requested_by"):
		if not body.get(k):
			return _err(400, f"{k} is required")
	cid = _id("SC")
	_set(f"shrc:{cid}", body)
	if body.get("emergency"):
		vid = _id("EOC")
		return 200, {"consent_id": cid, "status": "APPROVED", "visit_id": vid, "consent_token": _id("SHRT")}
	return 200, {"consent_id": cid, "status": "OTP_SENT"}


@route("POST", "/shr/consents/(?P<cid>[^/]+)/verify")
def shr_verify(params, body, headers, cid):
	if not _get(f"shrc:{cid}"):
		return _err(404, "Consent request not found")
	if str(body.get("otp")) != OTP:
		return _err(400, "Invalid OTP")
	return 200, {"visit_id": _id("EOC"), "consent_token": _id("SHRT"), "status": "APPROVED"}


@route("POST", "/shr/bundles")
def shr_bundle(params, body, headers):
	from hmis.engine.fhir_kenya import references_resolve

	b = body.get("bundle") or body
	if b.get("resourceType") != "Bundle" or b.get("type") != "collection" or not b.get("id"):
		return _err(400, "Bundle must be a collection with an id")
	if not any(e["resource"]["resourceType"] == "Encounter" for e in b.get("entry", [])):
		return _err(400, "Bundle must contain the Encounter")
	missing = references_resolve(b)
	if missing:
		return _err(400, f"Unresolved references: {', '.join(missing[:5])}")
	stored = _get("shr_records", {})
	for e in b["entry"]:
		stored[e["resource"]["id"]] = e["resource"]["resourceType"]
	_set("shr_records", stored)
	return 202, {"mediator_id": _id("MED"), "status": "QUEUED"}


@route("GET", "/shr/patient-records")
def shr_records(params, body, headers):
	stored = _get("shr_records", {})
	rid = params.get("resource_id")
	if rid:
		return 200, {"found": rid in stored, "total": 1 if rid in stored else 0}
	return 200, {"total": len(stored)}


@route("POST", "/shr/visits/(?P<vid>[^/]+)/close")
def shr_close(params, body, headers, vid):
	if not body.get("patient_incapable") and str(body.get("otp")) != OTP:
		return _err(400, "Invalid OTP")
	return 200, {"visit_id": vid, "status": "CLOSED"}


@route("GET", "/shr/ServiceRequest")
def service_requests(params, body, headers):
	seen = _get("referrals_served", False)
	if seen:
		return 200, {"resourceType": "Bundle", "type": "searchset", "total": 0, "entry": []}
	_set("referrals_served", True)
	sr = {"resourceType": "ServiceRequest", "id": _id("SR"), "status": "active", "intent": "order", "authoredOn": str(now_datetime()),
		"subject": {"identifier": {"value": _cr_for("12345678")}},
		"requester": {"identifier": {"value": "FID-47-115307-8"}},
		"reasonCode": [{"coding": [{"code": "5A11"}]}], "note": [{"text": "Endocrinology review please"}]}
	return 200, {"resourceType": "Bundle", "type": "searchset", "total": 1, "entry": [{"resource": sr, "search": {"mode": "match"}}]}
