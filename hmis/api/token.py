"""Queue tokens: issued before registration, converted to a real queue place on
proof of presence (geofence or signed QR), then linked to a registered patient
and a Patient Visit."""

from __future__ import annotations

import secrets
import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, get_url, getdate, now_datetime, nowdate

from hmis import compat
from hmis.engine import tokens as T
from hmis.utils.context import settings

GUEST_FIELDS = ["name", "token_number", "status", "service_point", "provisional_time", "queue_position", "estimated_wait_minutes", "checked_in_at"]


# --------------------------------------------------------------------------- helpers
def _sp(name):
	sp = frappe.get_cached_doc("HMIS Service Point", name)
	if not cint(sp.enabled):
		frappe.throw(_("Service point {0} is closed").format(name))
	return sp


def _qr_secret(sp):
	secret = compat.get_password("HMIS Service Point", sp.name, "qr_secret")
	if not secret:
		secret = secrets.token_urlsafe(24)
		doc = frappe.get_doc("HMIS Service Point", sp.name)
		doc.qr_secret = secret
		doc.flags.ignore_permissions = True
		doc.save()
	return secret


def _next_number(sp_name):
	"""Row-lock the service point so concurrent kiosks never duplicate numbers."""
	row = frappe.db.sql(
		"select name, token_prefix, last_token_date, last_sequence from `tabHMIS Service Point` where name=%s for update",
		sp_name,
		as_dict=True,
	)[0]
	today = getdate(nowdate())
	seq = T.next_sequence(row.last_sequence, getdate(row.last_token_date) if row.last_token_date else None, today)
	frappe.db.set_value("HMIS Service Point", sp_name, {"last_token_date": today, "last_sequence": seq}, update_modified=False)
	return T.format_token_number(row.token_prefix, seq)


def _people_ahead(sp_name):
	return frappe.db.count(
		"HMIS Queue Token",
		{"service_point": sp_name, "token_date": nowdate(), "status": ("in", list(T.WAITING) + [T.ISSUED])},
	)


def _public(doc):
	return {f: doc.get(f) for f in GUEST_FIELDS} | {"access_key": doc.get("access_key")}


def _check_key(doc, access_key):
	if frappe.session.user == "Guest" and (not access_key or not secrets.compare_digest(str(doc.access_key or ""), str(access_key))):
		frappe.throw(_("Invalid token key"), frappe.PermissionError)


def set_token_status(token, status, silent=False):
	doc = frappe.get_doc("HMIS Queue Token", token) if isinstance(token, str) else token
	if doc.status == status:
		return doc
	if not T.can_transition(doc.status, status):
		if silent:
			return doc
		T.assert_transition(doc.status, status)
	doc.status = status
	if status == T.IN_CONSULTATION:
		doc.called_at = now_datetime()
	if status in (T.COMPLETED, T.CANCELLED, T.NO_SHOW):
		doc.completed_at = now_datetime()
	doc.flags.ignore_permissions = True
	doc.save()
	recompute_queue(doc.service_point)
	return doc


# --------------------------------------------------------------------------- issue
@frappe.whitelist(allow_guest=True, methods=["POST"])
@compat.rate_limit(limit=10, seconds=600)
def issue_token(service_point, mobile_no=None, provisional_name=None, source=None, appointment=None, patient=None):
	"""Issue a token before registration (kiosk, online, SMS gateway or desk)."""
	sp = _sp(service_point)
	is_guest = frappe.session.user == "Guest"
	if is_guest:
		if not cint(sp.allow_remote_tokens):
			frappe.throw(_("Remote tokens are not enabled for {0}").format(sp.name))
		if not mobile_no:
			frappe.throw(_("Mobile number is required"))
		patient = appointment = None  # guests cannot attach records
		source = source if source in ("Online", "Kiosk", "SMS") else "Online"
	now = now_datetime()
	number = _next_number(sp.name)
	doc = frappe.get_doc(
		{
			"doctype": "HMIS Queue Token",
			"token_number": number,
			"service_point": sp.name,
			"company": sp.company,
			"token_date": nowdate(),
			"status": T.ISSUED,
			"source": source or "Desk",
			"mobile_no": mobile_no,
			"provisional_name": provisional_name,
			"patient": patient,
			"appointment": appointment,
			"issued_at": now,
			"provisional_time": T.provisional_time(now, _people_ahead(sp.name), flt(sp.avg_service_minutes), cint(sp.active_counters)),
			"access_key": secrets.token_urlsafe(16),
		}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	return _public(doc)


# --------------------------------------------------------------------------- check in
def _do_check_in(doc, method, lat=None, lng=None, accuracy=None, distance=None):
	T.assert_transition(doc.status, T.CHECKED_IN)
	doc.status = T.CHECKED_IN
	doc.checked_in_at = now_datetime()
	doc.checkin_method = method
	doc.checkin_latitude = flt(lat) if lat is not None else None
	doc.checkin_longitude = flt(lng) if lng is not None else None
	doc.checkin_accuracy_m = flt(accuracy) if accuracy is not None else None
	doc.checkin_distance_m = distance
	doc.flags.ignore_permissions = True
	doc.save()
	recompute_queue(doc.service_point)
	doc.reload()
	return doc


@frappe.whitelist(allow_guest=True, methods=["POST"])
@compat.rate_limit(limit=20, seconds=600)
def check_in(token, access_key=None, latitude=None, longitude=None, accuracy=None, qr_payload=None):
	"""Patient proves presence. QR wins over GPS when both are sent."""
	doc = frappe.get_doc("HMIS Queue Token", token)
	_check_key(doc, access_key)
	s = settings()
	if T.is_expired(get_datetime(doc.issued_at), now_datetime(), cint(s.token_validity_minutes)) and doc.status == T.ISSUED:
		set_token_status(doc, T.EXPIRED, silent=True)
		frappe.throw(_("This token has expired. Please take a new one."))
	sp = _sp(doc.service_point)

	if qr_payload:
		scanned = T.verify_qr(_qr_secret(sp), qr_payload, now_datetime(), cint(s.qr_rotate_minutes))
		if scanned != sp.name:
			frappe.throw(_("This QR code is not valid for {0} today").format(sp.service_point_name))
		return _public(_do_check_in(doc, "QR"))

	if sp.latitude is None or sp.longitude is None or (not flt(sp.latitude) and not flt(sp.longitude)):
		frappe.throw(_("Location check-in is not configured for this service point; scan the QR code instead"))
	res = T.check_geofence(
		flt(sp.latitude),
		flt(sp.longitude),
		flt(sp.geofence_radius_m) or 100,
		flt(latitude) if latitude not in (None, "") else None,
		flt(longitude) if longitude not in (None, "") else None,
		flt(accuracy) if accuracy not in (None, "") else None,
		flt(s.max_gps_accuracy_m) or 100,
	)
	if not res.inside:
		frappe.throw(_("{0}. You appear to be {1} m away.").format(res.reason, int(res.distance_m)) if res.distance_m != float("inf") else _(res.reason))
	return _public(_do_check_in(doc, "Geo", latitude, longitude, accuracy, res.distance_m))


@frappe.whitelist(methods=["POST"])
def desk_check_in(token):
	doc = frappe.get_doc("HMIS Queue Token", token)
	doc.check_permission("write")
	return _public(_do_check_in(doc, "Desk"))


@frappe.whitelist(allow_guest=True)
def token_status(token, access_key=None):
	doc = frappe.get_doc("HMIS Queue Token", token)
	_check_key(doc, access_key)
	return _public(doc)


# --------------------------------------------------------------------------- register
@frappe.whitelist(methods=["POST"])
def register_patient(token, patient=None, patient_data=None, practitioner=None, medical_department=None,
	payer_type="Cash", patient_policy=None, visit_type="OPD"):
	"""Front desk: attach an existing or new patient to a checked-in token and open the visit."""
	doc = frappe.get_doc("HMIS Queue Token", token)
	doc.check_permission("write")
	if doc.status == T.ISSUED:
		_do_check_in(doc, "Desk")  # patient is standing at the desk
	T.assert_transition(doc.status, T.REGISTERED)

	if not patient:
		data = frappe.parse_json(patient_data) if patient_data else {}
		if not data.get("first_name"):
			data["first_name"] = doc.provisional_name or _("Unknown")
		if doc.mobile_no and not data.get("mobile"):
			data["mobile"] = doc.mobile_no
		p = frappe.get_doc({"doctype": "Patient", **{k: v for k, v in data.items() if k not in ("doctype", "name")}})
		p.insert()
		patient = p.name

	sp = _sp(doc.service_point)
	visit = None
	if doc.appointment:
		from hmis.events.patient_appointment import ensure_visit

		visit = ensure_visit(frappe.get_doc("Patient Appointment", doc.appointment), status="Registered", payer_type=payer_type, patient_policy=patient_policy, service_point=sp.name)
	if not visit:
		visit = frappe.get_doc(
			{
				"doctype": "Patient Visit",
				"patient": patient,
				"company": sp.company,
				"visit_date": nowdate(),
				"status": "Registered",
				"visit_type": visit_type,
				"practitioner": practitioner,
				"medical_department": medical_department or sp.medical_department,
				"service_point": sp.name,
				"payer_type": payer_type,
				"patient_policy": patient_policy,
			}
		)
		visit.flags.ignore_permissions = True
		visit.insert()
	need_vitals = cint(settings().require_vitals_before_consultation)
	visit.queue_token = doc.name
	visit.status = "Awaiting Vitals" if need_vitals else "Ready for Consultation"
	if payer_type and visit.payer_type != payer_type:
		visit.payer_type = payer_type
		visit.patient_policy = patient_policy
	visit.flags.ignore_permissions = True
	visit.save()

	doc.patient = patient
	doc.visit = visit.name
	doc.status = T.REGISTERED
	doc.flags.ignore_permissions = True
	doc.save()
	set_token_status(doc, T.AWAITING_VITALS if need_vitals else T.READY, silent=True)
	return {"token": doc.name, "patient": patient, "visit": visit.name}


# --------------------------------------------------------------------------- queue
def recompute_queue(service_point):
	sp = frappe.get_cached_doc("HMIS Service Point", service_point)
	s = settings()
	rows = frappe.get_all(
		"HMIS Queue Token",
		filters={"service_point": service_point, "token_date": nowdate(), "status": ("in", list(T.WAITING))},
		fields=["name", "status", "checked_in_at", "appointment", "triage_level", "priority_group"],
	)
	appt_times = {}
	appts = [r.appointment for r in rows if r.appointment]
	if appts:
		for a in frappe.get_all("Patient Appointment", filters={"name": ("in", appts)}, fields=["name", "appointment_date", "appointment_time"]):
			if a.appointment_time is not None:
				appt_times[a.name] = get_datetime(f"{a.appointment_date} {a.appointment_time}")
	items = [
		T.QueueItem(
			r.name,
			r.status,
			get_datetime(r.checked_in_at) if r.checked_in_at else None,
			appt_times.get(r.appointment),
			cint(r.triage_level or 5),
			bool(r.priority_group),
		)
		for r in rows
	]
	ordered = T.queue_order(items, now_datetime(), cint(s.appointment_grace_minutes), cint(s.priority_bonus_minutes))
	for pos, it in enumerate(ordered, 1):
		frappe.db.set_value(
			"HMIS Queue Token",
			it.name,
			{"queue_position": pos, "estimated_wait_minutes": T.estimate_wait_minutes(pos, flt(sp.avg_service_minutes), cint(sp.active_counters))},
			update_modified=False,
		)
	frappe.publish_realtime("hmis_queue_update", {"service_point": service_point}, after_commit=True)
	return [it.name for it in ordered]


@frappe.whitelist()
def get_queue(service_point):
	frappe.has_permission("HMIS Queue Token", "read", throw=True)
	return frappe.get_all(
		"HMIS Queue Token",
		filters={"service_point": service_point, "token_date": nowdate(), "status": ("in", list(T.WAITING) + [T.IN_CONSULTATION])},
		fields=["name", "token_number", "status", "patient", "patient_name", "provisional_name", "queue_position", "estimated_wait_minutes", "triage_level", "visit"],
		order_by="queue_position asc",
	)


@frappe.whitelist(methods=["POST"])
def call_next(service_point, statuses=None):
	"""Doctor/nurse calls the next waiting patient (Ready for Consultation by default)."""
	frappe.has_permission("HMIS Queue Token", "write", throw=True)
	statuses = frappe.parse_json(statuses) if statuses else [T.READY]
	order = recompute_queue(service_point)
	for name in order:
		if frappe.db.get_value("HMIS Queue Token", name, "status") in statuses:
			doc = set_token_status(name, T.IN_CONSULTATION)
			if doc.visit:
				frappe.db.set_value("Patient Visit", doc.visit, "status", "In Consultation")
			frappe.publish_realtime("hmis_token_called", {"service_point": service_point, "token_number": doc.token_number}, after_commit=True)
			return _public(doc)
	return None


@frappe.whitelist(methods=["POST"])
def update_status(token, status):
	doc = frappe.get_doc("HMIS Queue Token", token)
	doc.check_permission("write")
	return _public(set_token_status(doc, status))


# --------------------------------------------------------------------------- QR display
def qr_checkin_url(service_point):
	sp = frappe.get_cached_doc("HMIS Service Point", service_point)
	payload = T.sign_qr(_qr_secret(sp), sp.name, now_datetime(), cint(settings().qr_rotate_minutes))
	from urllib.parse import urlencode

	return get_url("/hmis-checkin?" + urlencode({"sp": sp.name, "q": payload}))


@frappe.whitelist()
def get_service_point_qr(service_point):
	"""For the wall display at the location (refresh it every rotation period)."""
	frappe.has_permission("HMIS Service Point", "read", throw=True)
	url = qr_checkin_url(service_point)
	return {"url": url, "svg": _qr_svg(url), "rotate_minutes": cint(settings().qr_rotate_minutes)}


def _qr_svg(data):
	"""Rendered on the server (pyqrcode ships with Frappe for 2FA) so the signed
	payload never leaves the site."""
	try:
		import io

		import pyqrcode

		buf = io.BytesIO()
		pyqrcode.create(data, error="M").svg(buf, scale=6, background="white")
		return buf.getvalue().decode()
	except Exception:
		return None


# --------------------------------------------------------------------------- scheduler
def expire_stale_tokens():
	minutes = cint(settings().token_validity_minutes)
	if not minutes:
		return
	now = now_datetime()
	for t in frappe.get_all("HMIS Queue Token", filters={"status": T.ISSUED}, fields=["name", "issued_at"]):
		if t.issued_at and T.is_expired(get_datetime(t.issued_at), now, minutes):
			frappe.db.set_value("HMIS Queue Token", t.name, "status", T.EXPIRED, update_modified=False)


def mark_no_shows():
	"""Tokens from earlier days still waiting are closed as No Show; the visit
	stays open for the record but leaves today's queue."""
	for t in frappe.get_all(
		"HMIS Queue Token",
		filters={"status": ("in", list(T.WAITING)), "token_date": ("<", nowdate())},
		pluck="name",
	):
		frappe.db.set_value("HMIS Queue Token", t, {"status": T.NO_SHOW, "completed_at": now_datetime()}, update_modified=False)
