"""Durable queue for DHA calls that must not be lost (SHR bundles, claims,
visit closures). Processed by the scheduler in deadline order with
exponential backoff; dead items alert billing / records staff."""

from __future__ import annotations

import json

import frappe
from frappe.utils import add_to_date, cint, get_datetime, now_datetime

from hmis.dha.settings import dha
from hmis.engine import resilience as RS


def enqueue(operation, method, path, payload, ref=None, kind="other", deadline=None, key=None, reason=None):
	if key and frappe.db.exists("DHA Outbox", {"idempotency_key": key, "status": ("in", ["Pending", "Failed", "Sent"])}):
		return frappe.db.get_value("DHA Outbox", {"idempotency_key": key}, "name")
	doc = frappe.get_doc({
		"doctype": "DHA Outbox", "operation": operation, "kind": kind, "status": "Pending", "deadline": deadline,
		"next_attempt_at": now_datetime(), "idempotency_key": key, "method": method, "path": path,
		"payload": json.dumps(payload, default=str), "reference_doctype": ref[0] if ref else None,
		"reference_name": ref[1] if ref else None, "last_error": reason,
	})
	doc.flags.ignore_permissions = True
	doc.insert()
	return doc.name


def process(limit=50):
	"""Scheduler entry point (every few minutes)."""
	from hmis.dha.client import DHAClient, DHAError, Queued
	from hmis.dha.settings import enabled

	if not enabled():
		return 0
	s = dha()
	now = now_datetime()
	rows = frappe.get_all(
		"DHA Outbox",
		filters={"status": ("in", ["Pending", "Failed"]), "next_attempt_at": ("<=", now)},
		fields=["name", "kind", "deadline"],
		limit=500,
	)
	rows.sort(key=lambda r: RS.priority(get_datetime(r.deadline) if r.deadline else None, now, r.kind))
	done = 0
	client = DHAClient()
	for r in rows[:limit]:
		doc = frappe.get_doc("DHA Outbox", r.name)
		body = json.loads(doc.payload or "null")
		try:
			if doc.method.upper() == "GET":
				resp = client.request("GET", doc.path, params=body, operation=doc.operation, ref=(doc.reference_doctype, doc.reference_name) if doc.reference_doctype else None)
			else:
				resp = client.request(doc.method, doc.path, body=body, operation=doc.operation, ref=(doc.reference_doctype, doc.reference_name) if doc.reference_doctype else None)
			if isinstance(resp, Queued):
				continue
			doc.status = "Sent"
			doc.response = json.dumps(resp, default=str)[:20000]
			doc.mediator_id = (resp or {}).get("mediator_id") if isinstance(resp, dict) else None
			doc.last_error = None
			try:
				_after_success(doc, resp)
			except Exception:
				frappe.log_error(title=f"DHA outbox follow-up failed: {doc.name}")
			done += 1
		except DHAError as e:
			doc.attempts = cint(doc.attempts) + 1
			doc.last_error = str(e)[:500]
			if e.retryable and doc.attempts < (cint(s.max_attempts) or 12):
				doc.status = "Failed"
				doc.next_attempt_at = RS.next_attempt(doc.attempts, now, cint(s.retry_base_seconds) or 30)
			else:
				doc.status = "Dead"
				_alert_dead(doc)
		doc.flags.ignore_permissions = True
		doc.save()
	if not frappe.flags.in_test:
		frappe.db.commit()
	return done


def _after_success(doc, resp):
	"""Workflow-specific follow-up once a queued call lands."""
	if doc.kind == "shr_bundle" and doc.reference_doctype == "Patient Visit":
		frappe.db.set_value("Patient Visit", doc.reference_name, "shr_status", "Sent")
	elif doc.kind == "shr_close" and doc.reference_doctype == "Patient Visit":
		frappe.db.set_value("Patient Visit", doc.reference_name, "shr_status", "Closed")
	elif doc.kind == "emergency_claim" and doc.reference_doctype == "Patient Visit":
		# ECCIF opened while DHA was down: create the claim now so the consent token is kept
		from hmis.dha import service

		v = frappe.get_doc("Patient Visit", doc.reference_name)
		if not v.sha_claim:
			body = frappe.parse_json(doc.payload) or {}
			pres = get_datetime(v.presentation_time) if v.presentation_time else get_datetime(doc.creation)
			service._new_claim(v, "EMERGENCY", resp or {}, service.intervention(body.get("intervention_code")), pres)
	elif doc.kind in ("claim", "emergency_claim") and doc.reference_doctype == "SHA Claim":
		frappe.db.set_value("SHA Claim", doc.reference_name, {"status": "Submitted", "submitted_on": now_datetime()})


def confirm_shr(limit=50):
	"""SHR writes are asynchronous: read each sent bundle back and mark it Confirmed."""
	from hmis.dha.client import DHAError, call

	for o in frappe.get_all("DHA Outbox", filters={"kind": "shr_bundle", "status": "Sent"}, fields=["name", "reference_name", "mediator_id", "payload"], limit=limit):
		bundle = json.loads(o.payload or "{}").get("bundle") or json.loads(o.payload or "{}")
		enc = next((e["resource"]["id"] for e in bundle.get("entry", []) if e["resource"]["resourceType"] == "Encounter"), None)
		try:
			res = call("GET", "/shr/patient-records", params={"resource_id": enc, "resource_type": "Encounter"}, operation="shr.confirm")
		except DHAError:
			continue
		if res and (res.get("found") or res.get("total")):
			frappe.db.set_value("DHA Outbox", o.name, "status", "Confirmed")
			if o.reference_name:
				frappe.db.set_value("Patient Visit", o.reference_name, "shr_status", "Confirmed")


def _alert_dead(doc):
	users = frappe.get_all("Has Role", filters={"role": ("in", ["HMIS Billing", "HMIS Administrator"]), "parenttype": "User"}, pluck="parent", distinct=True)[:10]
	for u in users:
		frappe.get_doc({
			"doctype": "ToDo", "allocated_to": u, "reference_type": "DHA Outbox", "reference_name": doc.name,
			"description": f"DHA call failed permanently: {doc.operation} ({doc.last_error})",
		}).insert(ignore_permissions=True)


def deadline_alerts():
	"""Hourly: items within 6 hours of their deadline and still not sent."""
	soon = add_to_date(now_datetime(), hours=6)
	for o in frappe.get_all("DHA Outbox", filters={"status": ("in", ["Pending", "Failed"]), "deadline": ("<=", soon)}, fields=["name", "operation", "deadline"]):
		frappe.publish_realtime("hmis_dha_deadline", {"outbox": o.name, "operation": o.operation, "deadline": str(o.deadline)}, after_commit=True)
