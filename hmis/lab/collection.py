"""Sample Collection workflow (LAB-018): sample numbers and labels, collection, ward issue and
handover, dispatch. It ends when the lab receives the sample or it is sent out as outsourced."""

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, now_datetime

from hmis.engine import lab as L
from hmis.lab import common as C

SAMPLE_FIELDS = ["name", "sample_no", "patient", "patient_name", "status", "specimen_type", "container", "collection_point", "admission", "visit",
	"bed", "planned_collection", "labelled_on", "issued_on", "collected_on", "handover", "recollection_of"]


def _order_key(r):
	return f"{r.order_doctype or ''}:{r.order_name or ''}"


def _episode(r):
	return r.admission or r.visit or ""


@frappe.whitelist()
def worklist(collection_point=None, kind="OP Counter", patient=None, show_done=0):
	"""Requests awaiting a sample and samples still in collection, for one collection point."""
	C.need(C.ROLE_COLLECT, _("see the collection worklist"))
	rf = {"status": ("in", ["Awaiting Sample", "Awaiting Recollection"])}
	if patient:
		rf["patient"] = patient
	if kind == "IPD Ward":
		rf["admission"] = ("is", "set")
		if collection_point:
			rf["collection_point"] = collection_point
	else:
		rf["admission"] = ("is", "not set")
	reqs = frappe.get_all("HMIS Lab Request", filters=rf, fields=["name", "patient", "patient_name", "template", "specimen_type", "container", "status",
		"priority", "bill", "admission", "visit", "order_doctype", "order_name", "outsourced_in_master", "planned_collection", "collection_point"],
		order_by="creation asc", limit=500)
	sf = {"status": ("not in", L.COLLECTION_DONE)}
	if collection_point:
		sf["collection_point"] = collection_point
	if patient:
		sf["patient"] = patient
	samples = frappe.get_all("HMIS Lab Sample", filters=sf, fields=SAMPLE_FIELDS, order_by="creation asc", limit=500)
	for s in samples:
		s.tests = frappe.get_all("HMIS Lab Sample Test", filters={"parent": s.name, "removed": 0}, fields=["request", "template", "route"])
	colours = {c.name: c for c in frappe.get_all("HMIS Container", fields=["name", "colour", "colour_code"])}
	for row in reqs + samples:
		c = colours.get(row.container)
		row.container_colour = c.colour if c else None
		row.container_code = c.colour_code if c else None
	return {"requests": reqs, "samples": samples, "outsourced_default": None}


def _bed(admission):
	if not admission:
		return None
	return frappe.db.get_value("HMIS Admission", admission, "bed")


@frappe.whitelist(methods=["POST"])
def generate(requests, collection_point, planned_collection=None):
	"""Generate Sample No (LAB-005): group by patient, episode, order, specimen and container;
	reuse a matching sample that is not collected yet; never generate at ordering."""
	C.need(C.ROLE_COLLECT, _("generate sample numbers"))
	names = frappe.parse_json(requests) if isinstance(requests, str) else list(requests)
	cp = frappe.get_cached_doc("HMIS Collection Point", collection_point)
	if cp.kind == "IPD Ward" and cp.label_issue == "Ward prints labels" and not set(frappe.get_roles()) & {"HMIS Nurse", "HMIS Phlebotomist", "System Manager"}:
		frappe.throw(_("Labels for {0} are printed on the ward").format(cp.name))
	docs = [frappe.get_doc("HMIS Lab Request", n) for n in names]
	for d in docs:  # pick up master changes since ordering
		info = C.template_lab_info(d.template)
		d.specimen_type, d.container = info.hmis_specimen_type, info.hmis_container
	reqs = [L.Request(d.name, d.patient, _episode(d), _order_key(d), d.template, d.specimen_type, d.container, d.sample, d.status) for d in docs]
	opens = [L.OpenSample(s.name, s.patient, s.admission or s.visit or "", s.order_key or "", s.specimen_type, s.container, s.status)
		for s in frappe.get_all("HMIS Lab Sample", filters={"patient": ("in", list({d.patient for d in docs}) or [""]), "status": ("in", L.SAMPLE_REUSABLE)},
			fields=["name", "patient", "admission", "visit", "order_key", "specimen_type", "container", "status"])]
	reuse, groups = C.guard(L.plan_samples, reqs, opens)
	by_name = {d.name: d for d in docs}
	out = []
	for key, members in groups.items():
		first = by_name[members[0]]
		sample_name = reuse.get(key)
		if sample_name:
			sample = frappe.get_doc("HMIS Lab Sample", sample_name)
		else:
			no, code = C.next_sample_no(first.company, collection_point)
			previous = [by_name[m].previous_samples for m in members if by_name[m].previous_samples]
			sample = frappe.get_doc({"doctype": "HMIS Lab Sample", "sample_no": no, "patient": first.patient, "company": first.company,
				"collection_point": collection_point, "branch_code": code, "visit": first.visit, "admission": first.admission, "order_key": key[2],
				"specimen_type": key[3], "container": key[4], "status": "Labelled", "bed": _bed(first.admission),
				"planned_collection": planned_collection or first.planned_collection, "labelled_by": frappe.session.user, "labelled_on": now_datetime(),
				"recollection_of": (previous[0].split("\n")[-1] if previous else None)})
		for m in members:
			d = by_name[m]
			sample.append("tests", {"request": m, "template": d.template, "bill": d.bill})
		sample.flags.ignore_permissions = True
		sample.save() if sample_name else sample.insert()
		if sample.recollection_of:
			frappe.db.set_value("HMIS Lab Sample", sample.recollection_of, "recollected_as", sample.name)
		for m in members:
			frappe.db.set_value("HMIS Lab Request", m, {"sample": sample.name, "status": "Labelled", "specimen_type": key[3], "container": key[4],
				"collection_point": collection_point})
			lt = by_name[m].lab_test
			if lt:  # recollection: the test keeps its number and moves to the new sample
				frappe.db.set_value("Lab Test", lt, "hmis_sample", sample.name)
		C.event("SAMPLE_GENERATED", "HMIS Lab Sample", sample.name, sample=sample.name,
			details={"requests": members, "reused": bool(sample_name), "recollection_of": sample.recollection_of})
		out.append(sample.name)
	return out


def _sample(name):
	return frappe.get_doc("HMIS Lab Sample", name)


def _move(s, new, **fields):
	C.guard(L.sample_move, s.status, new)
	fields["status"] = new
	s.db_set(fields)
	req_status = {"Labelled": "Labelled", "Issued to Ward": "Issued to Ward", "Collected": "Collected", "Handed Over": "Handed Over",
		"Dispatched": "Dispatched"}.get(new)
	if req_status:
		for t in s.tests:
			if not t.removed and not (new == "Dispatched" and t.route):
				frappe.db.set_value("HMIS Lab Request", t.request, "status", req_status)


@frappe.whitelist(methods=["POST"])
def print_label(sample):
	"""Print or reprint a label: the number never changes; every print is logged (LAB-019)."""
	C.need(C.ROLE_COLLECT, _("print sample labels"))
	s = _sample(sample)
	s.db_set("label_prints", cint(s.label_prints) + 1)
	C.event("LABEL_PRINTED" if cint(s.label_prints) == 1 else "LABEL_REPRINTED", "HMIS Lab Sample", s.name, sample=s.name)
	return frappe.utils.get_url(f"/printview?doctype=HMIS%20Lab%20Sample&name={s.name}&format=HMIS%20Sample%20Label&no_letterhead=1")


@frappe.whitelist(methods=["POST"])
def issue_to_ward(samples):
	"""IPD: labelled tubes handed to the ward (LAB-019)."""
	C.need(C.ROLE_COLLECT, _("issue labels"))
	for name in frappe.parse_json(samples):
		s = _sample(name)
		_move(s, "Issued to Ward", issued_by=frappe.session.user, issued_on=now_datetime())
		C.event("ISSUED_TO_WARD", "HMIS Lab Sample", s.name, sample=s.name)


@frappe.whitelist(methods=["POST"])
def collect(samples, collected_on=None, scanned_patient=None):
	"""Collect Sample. On a ward the patient (wristband) must match the tube label (LAB-020);
	the actual collection time is stored, not the time of entry."""
	C.need(C.ROLE_COLLECT, _("collect samples"))
	when = get_datetime(collected_on) if collected_on else now_datetime()
	if when > now_datetime():
		frappe.throw(_("Collection time cannot be in the future"))
	for name in frappe.parse_json(samples) if isinstance(samples, str) else samples:
		s = _sample(name)
		cp_kind = frappe.get_cached_value("HMIS Collection Point", s.collection_point, "kind") if s.collection_point else "OP Counter"
		if cp_kind == "IPD Ward":
			C.guard(L.check_patient_match, s.patient, scanned_patient)
		_move(s, "Collected", collected_by=frappe.session.user, collected_on=when)
		C.event("COLLECTED", "HMIS Lab Sample", s.name, sample=s.name, details={"collected_on": str(when)})


@frappe.whitelist(methods=["POST"])
def decollect(sample, reason):
	"""Undo a collection recorded by mistake; only before the lab receives it (LAB-012)."""
	C.need(C.ROLE_COLLECT, _("de-collect"))
	s = _sample(sample)
	if not L.can_decollect(s.status):
		frappe.throw(_("Sample {0} is {1}; after receipt only Reject is possible").format(s.name, s.status))
	if s.handover:
		frappe.db.set_value("HMIS Sample Handover Item", {"parent": s.handover, "sample": s.name}, "missing", 1)
	s.db_set({"status": "Labelled", "collected_by": None, "collected_on": None, "handover": None, "dispatched_by": None, "dispatched_on": None})
	for t in s.tests:
		if not t.removed:
			frappe.db.set_value("HMIS Lab Request", t.request, {"status": "Labelled", "route": None})
			frappe.db.set_value("HMIS Lab Sample Test", t.name, "route", None)
	C.event("DECOLLECTED", "HMIS Lab Sample", s.name, sample=s.name, details=reason)


@frappe.whitelist(methods=["POST"])
def hand_over(samples, porter=None):
	"""IPD: collected tubes go to the lab as one handover with a list (LAB-020)."""
	C.need(C.ROLE_COLLECT, _("hand over samples"))
	docs = [_sample(n) for n in frappe.parse_json(samples)]
	if not docs:
		frappe.throw(_("Select the tubes to hand over"))
	cps = {d.collection_point for d in docs}
	if len(cps) > 1:
		frappe.throw(_("A handover is for one ward"))
	ho = frappe.get_doc({"doctype": "HMIS Sample Handover", "collection_point": docs[0].collection_point, "company": docs[0].company,
		"handed_over_by": frappe.session.user, "handed_over_on": now_datetime(), "porter": porter, "status": "Handed Over",
		"items": [{"sample": d.name, "patient": d.patient, "collected_on": d.collected_on} for d in docs]})
	ho.insert(ignore_permissions=True)
	for d in docs:
		_move(d, "Handed Over", handover=ho.name)
		C.event("HANDED_OVER", "HMIS Sample Handover", ho.name, sample=d.name)
	return ho.name


@frappe.whitelist()
def dispatch_default(requests):
	names = frappe.parse_json(requests)
	return L.dispatch_default([bool(cint(frappe.db.get_value("HMIS Lab Request", n, "outsourced_in_master"))) for n in names])


@frappe.whitelist(methods=["POST"])
def dispatch(requests, outsourced=0):
	"""Dispatch (LAB-006): the selected tests go in-house or outsourced according to the box.
	Tests of one tube may take different routes (device failure); the sample number never changes."""
	C.need(C.ROLE_COLLECT, _("dispatch samples"))
	names = frappe.parse_json(requests) if isinstance(requests, str) else list(requests)
	from hmis.lab import tests as T

	touched = set()
	for n in names:
		r = frappe.get_doc("HMIS Lab Request", n)
		if not r.sample:
			frappe.throw(_("{0} has no sample yet").format(r.template))
		s = _sample(r.sample)
		if s.status not in ("Collected", "Handed Over", "Dispatched"):
			frappe.throw(_("Sample {0} is {1}; collect it first").format(s.name, s.status))
		route, override = L.dispatch_route(bool(cint(outsourced)), bool(cint(r.outsourced_in_master)))
		r.db_set({"route": route, "status": "Dispatched"})
		frappe.db.set_value("HMIS Lab Sample Test", {"parent": s.name, "request": n}, "route", route)
		C.event("DISPATCHED", "HMIS Lab Request", n, sample=s.name, details={"route": route, "manual_override": override})
		if route == "Outsourced":
			T.create(r, route, s)  # appears in Outsourced Investigations (LAB-008)
		touched.add(s.name)
	for name in touched:
		s = _sample(name)
		live = [t for t in s.tests if not t.removed]
		routes = {t.route for t in live}
		if s.status != "Dispatched" and all(routes):
			if routes == {"Outsourced"}:
				C.guard(L.sample_move, s.status, "Sent Out")
				s.db_set({"status": "Sent Out", "dispatched_by": frappe.session.user, "dispatched_on": now_datetime()})
			else:
				s.db_set({"status": "Dispatched" if s.status == "Collected" else s.status, "dispatched_by": frappe.session.user, "dispatched_on": now_datetime()})


def flag_overdue():
	"""Hourly: labels issued and not collected, handovers not received (LAB-019/020)."""
	if not C.enabled():
		return
	s = C.settings()
	now = now_datetime()
	for row in frappe.get_all("HMIS Lab Sample", filters={"status": "Issued to Ward"}, fields=["name", "issued_on", "planned_collection"]):
		since = row.planned_collection or row.issued_on
		if L.is_overdue(get_datetime(since) if since else None, cint(s.label_overdue_minutes), now) and not frappe.db.exists(
			"HMIS Lab Event", {"sample": row.name, "event": "LABEL_OVERDUE"}):
			C.event("LABEL_OVERDUE", "HMIS Lab Sample", row.name, sample=row.name)
	for row in frappe.get_all("HMIS Lab Sample", filters={"status": "Handed Over"}, fields=["name", "handover"]):
		at = frappe.db.get_value("HMIS Sample Handover", row.handover, "handed_over_on") if row.handover else None
		if L.is_overdue(get_datetime(at) if at else None, cint(s.handover_overdue_minutes), now) and not frappe.db.exists(
			"HMIS Lab Event", {"sample": row.name, "event": "HANDOVER_OVERDUE"}):
			C.event("HANDOVER_OVERDUE", "HMIS Lab Sample", row.name, sample=row.name)
