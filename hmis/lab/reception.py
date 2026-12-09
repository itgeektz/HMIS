"""Sample Reception (LAB-021): scan a tube, receive or reject it; receive a ward handover in one go.

Receiving ends collection and creates one Lab Test per in-house test on the tube, each with its own
Lab Test Number and status Received. Rejection is final for that tube: its tests go back to
collection to be collected under a new sample number linked to the rejected one.
"""

import frappe
from frappe import _
from frappe.utils import cint, now_datetime

from hmis.engine import lab as L
from hmis.lab import common as C


@frappe.whitelist()
def scan(code):
	"""A sample number or a handover number."""
	C.need(C.ROLE_RECEIVE, _("use sample reception"))
	code = (code or "").strip()
	if frappe.db.exists("HMIS Lab Sample", code):
		s = frappe.get_doc("HMIS Lab Sample", code)
		return {"kind": "sample", "sample": s.as_dict(), "tests": [t.as_dict() for t in s.tests if not t.removed],
			"can_receive": s.status in ("Collected", "Dispatched", "Handed Over"), "can_reject": s.status in ("Collected", "Dispatched", "Handed Over")}
	if frappe.db.exists("HMIS Sample Handover", code):
		ho = frappe.get_doc("HMIS Sample Handover", code)
		return {"kind": "handover", "handover": ho.as_dict()}
	frappe.throw(_("No sample or handover {0}").format(code))


def _receive(s):
	from hmis.lab import tests as T

	C.guard(L.sample_move, s.status, "Received")
	s.db_set({"status": "Received", "received_by": frappe.session.user, "received_on": now_datetime()})
	made = []
	for t in s.tests:
		if t.removed or t.route == "Outsourced":
			continue
		r = frappe.get_doc("HMIS Lab Request", t.request)
		if r.status == "Cancelled":
			continue
		lt = T.create(r, "In-house", s)
		frappe.db.set_value("HMIS Lab Sample Test", t.name, {"route": "In-house", "lab_test": lt})
		made.append(lt)
	if s.handover:
		frappe.db.set_value("HMIS Sample Handover Item", {"parent": s.handover, "sample": s.name}, {"received": 1, "missing": 0})
		_handover_status(s.handover)
	C.event("RECEIVED", "HMIS Lab Sample", s.name, sample=s.name, details={"lab_tests": made})
	return made


def _handover_status(name):
	items = frappe.get_all("HMIS Sample Handover Item", filters={"parent": name}, fields=["received"])
	done = sum(1 for i in items if i.received)
	status = "Received" if done == len(items) else ("Partly Received" if done else "Handed Over")
	frappe.db.set_value("HMIS Sample Handover", name, {"status": status, "received_by": frappe.session.user, "received_on": now_datetime()})


@frappe.whitelist(methods=["POST"])
def receive(sample):
	C.need(C.ROLE_RECEIVE, _("receive samples"))
	return _receive(frappe.get_doc("HMIS Lab Sample", sample))


@frappe.whitelist(methods=["POST"])
def receive_handover(handover, scanned):
	"""Receive the tubes scanned from a handover list; missing tubes are reported against the list."""
	C.need(C.ROLE_RECEIVE, _("receive samples"))
	ho = frappe.get_doc("HMIS Sample Handover", handover)
	scanned = frappe.parse_json(scanned) if isinstance(scanned, str) else list(scanned)
	expected = [i.sample for i in ho.items if not i.received]
	missing, extra = L.handover_check(expected, scanned)
	received = []
	for name in scanned:
		if name in expected:
			received.extend(_receive(frappe.get_doc("HMIS Lab Sample", name)))
	if missing:
		for m in missing:
			frappe.db.set_value("HMIS Sample Handover Item", {"parent": ho.name, "sample": m}, "missing", 1)
		frappe.db.set_value("HMIS Sample Handover", ho.name, "missing_note", _("Missing: {0}").format(", ".join(missing)))
		C.event("HANDOVER_MISSING", "HMIS Sample Handover", ho.name, details={"missing": missing})
	return {"lab_tests": received, "missing": missing, "not_on_list": extra}


@frappe.whitelist(methods=["POST"])
def reject(sample, reason, note=None):
	"""Reject with a reason; the tests return for recollection under a new sample number."""
	C.need(C.ROLE_RECEIVE, _("reject samples"))
	if not reason or not frappe.db.exists("HMIS Sample Rejection Reason", reason):
		frappe.throw(_("Choose a rejection reason"))
	s = frappe.get_doc("HMIS Lab Sample", sample)
	C.guard(L.sample_move, s.status, "Rejected")
	s.db_set({"status": "Rejected", "rejected_by": frappe.session.user, "rejected_on": now_datetime(), "rejection_reason": reason, "rejection_note": note})
	alert = []
	for t in s.tests:
		if t.removed or t.route == "Outsourced":
			continue
		r = frappe.get_doc("HMIS Lab Request", t.request)
		if r.status == "Cancelled":
			continue
		prev = "\n".join(filter(None, [r.previous_samples, s.name]))
		r.db_set({"status": "Awaiting Recollection", "sample": None, "route": None, "previous_samples": prev})
		times = frappe.db.count("HMIS Lab Sample", {"patient": s.patient, "status": "Rejected", "name": ("in", prev.split("\n"))})
		if times >= (cint(C.settings().rejection_alert_count) or 2):
			alert.append(r.template)
	if s.handover:
		frappe.db.set_value("HMIS Sample Handover Item", {"parent": s.handover, "sample": s.name}, "received", 1)
		_handover_status(s.handover)
	C.event("REJECTED", "HMIS Lab Sample", s.name, sample=s.name, details={"reason": reason, "note": note})
	if alert:
		C.event("REPEATED_REJECTION", "HMIS Lab Sample", s.name, sample=s.name, details={"tests": alert})
		_notify_section_heads(s, alert, reason)
	return {"recollect": [t.request for t in s.tests if not t.removed and t.route != "Outsourced"], "repeated": alert}


def _notify_section_heads(s, tests, reason):
	users = [u for u in frappe.get_all("Has Role", filters={"role": "HMIS Pathologist", "parenttype": "User"}, pluck="parent") if u != "Administrator"]
	for u in users[:20]:
		frappe.get_doc({"doctype": "Notification Log", "for_user": u, "type": "Alert", "document_type": "HMIS Lab Sample", "document_name": s.name,
			"subject": _("Repeated sample rejection for {0}: {1} ({2})").format(s.patient_name or s.patient, ", ".join(tests), reason)}).insert(ignore_permissions=True)
