"""HTTP client for the DHA HIE middleware.

* OAuth client-credentials token cached in redis; X-Facility-Id header.
* Every call logged to DHA Transaction Log with secrets, tokens and OTPs redacted.
* Circuit breaker shared across workers (redis); when open, calls that can wait
  are queued in DHA Outbox instead of failing (offline fallback).
* Environment "Mock" routes to hmis.dha.mock: same contract, no network.
"""

from __future__ import annotations

import json
import time

import frappe
from frappe.utils import cint, get_datetime, now_datetime

from hmis import compat
from hmis.dha.settings import dha, on
from hmis.engine import resilience as RS

TOKEN_KEY = "hmis:dha:token"
BREAKER_KEY = "hmis:dha:breaker"
SECRET_KEYS = {"client_secret", "access_token", "consent_token", "otp", "password", "auth_guid", "token", "x-consent-token", "authorization"}


class DHAError(Exception):
	def __init__(self, message, status=None, body=None, retryable=False, trace_id=None):
		super().__init__(message)
		self.status, self.body, self.retryable, self.trace_id = status, body, retryable, trace_id


class Queued(dict):
	"""Returned instead of a response when the call was parked in the outbox."""


def redact(obj):
	if isinstance(obj, dict):
		return {k: ("***" if str(k).lower() in SECRET_KEYS else redact(v)) for k, v in obj.items()}
	if isinstance(obj, list):
		return [redact(x) for x in obj]
	return obj


def _breaker() -> RS.Breaker:
	s = dha()
	raw = frappe.cache().get_value(BREAKER_KEY) or {}
	b = RS.Breaker(raw.get("state", RS.CLOSED), raw.get("failures", 0), get_datetime(raw["opened_at"]) if raw.get("opened_at") else None,
		cint(s.breaker_threshold) or 5, cint(s.breaker_cooldown_seconds) or 120)
	return b


def _save_breaker(b: RS.Breaker):
	frappe.cache().set_value(BREAKER_KEY, {"state": b.state, "failures": b.failures, "opened_at": str(b.opened_at) if b.opened_at else None})


def breaker_state() -> dict:
	b = _breaker()
	return {"state": b.state, "failures": b.failures, "opened_at": str(b.opened_at) if b.opened_at else None}


def reset_breaker():
	frappe.cache().delete_value(BREAKER_KEY)


class DHAClient:
	def __init__(self):
		self.s = dha()
		self.env = self.s.environment or "Mock"

	@property
	def base_url(self):
		if self.env == "Production":
			return (self.s.base_url_production or "").rstrip("/")
		return (self.s.base_url_uat or "").rstrip("/")

	# ------------------------------------------------------------------ token
	def token(self):
		cached = frappe.cache().get_value(TOKEN_KEY)
		if cached:
			return cached
		if self.env == "Mock":
			tok, ttl = "mock-access-token", 3600
		else:
			import requests

			secret = compat.get_password("DHA Settings", "DHA Settings", "client_secret")
			r = requests.post(self.base_url + (self.s.auth_path or "/auth/token"),
				data={"grant_type": "client_credentials", "client_id": self.s.client_id, "client_secret": secret},
				timeout=cint(self.s.timeout_seconds) or 15)
			if r.status_code >= 400:
				raise DHAError(f"DHA authentication failed ({r.status_code})", r.status_code, r.text[:500])
			data = r.json()
			tok, ttl = data.get("access_token"), int(data.get("expires_in") or 3600)
		frappe.cache().set_value(TOKEN_KEY, tok, expires_in_sec=max(ttl - 60, 60))
		return tok

	# ------------------------------------------------------------------ request
	def request(self, method, path, params=None, body=None, operation=None, ref=None, headers=None,
		queue_on_failure=False, kind="other", deadline=None, idempotency_key=None):
		now = now_datetime()
		b = _breaker()
		if not b.allow(now):
			_save_breaker(b)
			if queue_on_failure and on("feature_offline_queue"):
				return self._queue(method, path, params, body, operation, ref, kind, deadline, idempotency_key, "Circuit open: DHA unavailable")
			raise DHAError("DHA is unavailable (circuit open); try again shortly", retryable=True)

		hdrs = {"Authorization": f"Bearer {self.token()}", "Accept": "application/json"}
		if cint(self.s.send_facility_header) and self.s.facility_code:
			hdrs["X-Facility-Id"] = self.s.facility_code
		hdrs.update(headers or {})
		started = time.time()
		status, data, err, trace = None, None, None, None
		try:
			if self.env == "Mock":
				from hmis.dha import mock

				status, data = mock.handle(method.upper(), path, params or {}, body or {}, hdrs)
			else:
				import requests

				ct = "application/fhir+json" if path.startswith("/shr/bundles") else "application/json"
				r = requests.request(method.upper(), self.base_url + path, params=params, data=json.dumps(body) if body is not None else None,
					headers=dict(hdrs, **{"Content-Type": ct}), timeout=cint(self.s.timeout_seconds) or 15)
				status = r.status_code
				try:
					data = r.json()
				except ValueError:
					data = {"raw": r.text[:2000]}
			trace = (data or {}).get("trace_id") if isinstance(data, dict) else None
		except Exception as e:  # network / timeout
			err = str(e)[:500]
		ok = status is not None and status < 400
		b.record(ok or (status is not None and status < 500 and status not in RS.RETRYABLE_STATUS), now)
		_save_breaker(b)
		self._log(operation or path, method, path, status, ok, int((time.time() - started) * 1000), body, data, err, trace, ref)
		if ok:
			return data if data is not None else {}
		retry = RS.retryable(status, network_error=err is not None)
		if retry and queue_on_failure and on("feature_offline_queue"):
			return self._queue(method, path, params, body, operation, ref, kind, deadline, idempotency_key, err or f"HTTP {status}")
		message = _message(data) or err or f"DHA error {status}"
		raise DHAError(message, status, data, retry, trace)

	def _log(self, operation, method, path, status, ok, ms, req, resp, err, trace, ref):
		try:
			frappe.get_doc({
				"doctype": "DHA Transaction Log", "operation": operation, "method": method, "path": path,
				"status_code": status or 0, "ok": 1 if ok else 0, "duration_ms": ms, "environment": self.env,
				"trace_id": trace, "reference_doctype": ref[0] if ref else None, "reference_name": ref[1] if ref else None,
				"user": frappe.session.user, "error": err,
				"request_body": json.dumps(redact(req), default=str)[:20000] if req else None,
				"response_body": json.dumps(redact(resp), default=str)[:20000] if resp is not None else None,
			}).db_insert()
		except Exception:
			frappe.log_error(title="DHA transaction log failed")

	def _queue(self, method, path, params, body, operation, ref, kind, deadline, key, reason):
		from hmis.dha.outbox import enqueue

		name = enqueue(operation or path, method, path, body if body is not None else params, ref, kind, deadline, key, reason)
		return Queued(queued=True, outbox=name, reason=reason)


def _message(data):
	if isinstance(data, dict):
		for k in ("message", "detail", "error", "error_description"):
			if data.get(k):
				return str(data[k])
	return None


def call(method, path, **kw):
	return DHAClient().request(method, path, **kw)
