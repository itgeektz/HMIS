"""Lab Tests (LAB-022): one Lab Test per test, own number and status; bill and sample are references.

Actions are applied test by test; a test not eligible is skipped and named, the rest proceed.
Results are entered on the Lab Test form. Release snapshots the result as a version; Amend opens the
next version while the released one stays valid until the new one is released (LAB-011).
"""

import json

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, now_datetime

from hmis.engine import lab as L
from hmis.lab import common as C

RESULT_TABLES = {"normal_test_items": ("result_value", "secondary_uom_result", "lab_test_comment"),
	"descriptive_test_items": ("result_value",), "organism_test_items": ("colony_population", "colony_uom"),
	"sensitivity_test_items": ("antibiotic_sensitivity",)}


def create(req, route, sample):
	"""Lab Test for a request: at receipt (in-house) or at dispatch as outsourced."""
	if req.lab_test and frappe.db.exists("Lab Test", req.lab_test):
		frappe.db.set_value("Lab Test", req.lab_test, {"hmis_sample": sample.name, "hmis_route": route})
		req.db_set({"status": "In Lab"})
		return req.lab_test
	from hmis.healthcare.doctype.lab_test.lab_test import create_lab_test_doc

	template = frappe.get_cached_doc("Lab Test Template", req.template)
	patient = frappe.get_doc("Patient", req.patient)
	lt = create_lab_test_doc(req.ordering_practitioner, patient, template, req.company, invoiced=bool(req.bill))
	lt.update({"hmis_lab_status": L.OUT_PENDING if route == "Outsourced" else L.RECEIVED, "hmis_route": route, "hmis_sample": sample.name,
		"hmis_request": req.name, "hmis_bill": req.bill, "hmis_bill_item": req.bill_item, "hmis_version": 1, "hmis_verify_levels": C.verify_levels(req.template),
		"hmis_verified_levels": 0})
	if route == "Outsourced":
		lt.hmis_external_lab = frappe.get_cached_value("Lab Test Template", req.template, "hmis_external_lab")
	lt.flags.ignore_permissions = True
	lt.flags.hmis_lab_internal = True
	lt.insert(set_name=C.next_lab_test_no())
	req.db_set({"lab_test": lt.name, "status": "In Lab", "route": route})
	C.event("LAB_TEST_CREATED", "Lab Test", lt.name, sample=sample.name, lab_test=lt.name, details={"route": route, "request": req.name})
	return lt.name


def _has_results(lt):
	for table, fields in RESULT_TABLES.items():
		for row in lt.get(table) or []:
			if any(row.get(f) not in (None, "") for f in fields):
				return True
	return bool(lt.get("hmis_external_report"))


def _results(lt):
	return {table: [{f: row.get(f) for f in ("idx", "lab_test_name", "lab_test_event", "lab_test_particulars", "lab_test_uom", "normal_range") + fields
		if row.get(f) not in (None, "")} for row in (lt.get(table) or [])] for table, fields in RESULT_TABLES.items() if lt.get(table)}


def state(lt, unsaved=False):
	return L.TestState(lt.name, lt.hmis_lab_status or L.RECEIVED, cint(lt.hmis_verify_levels), cint(lt.hmis_verified_levels), lt.hmis_route or "In-house",
		lt.hmis_result_mode or None, _has_results(lt), unsaved, lt.hmis_lab_status == L.AMENDING, bool(cint(C.settings().skip_proceed_to_result)))


def on_validate(doc, method=None):
	"""Lab Test saved from the form: a changed result needs verifying again (LAB-009 / LAB-011)."""
	if not doc.get("hmis_lab_status") or doc.flags.get("hmis_lab_internal") or doc.is_new():
		return
	before = doc.get_doc_before_save()
	if not before or _results(before) == _results(doc):
		return
	st = state(before)
	why = L.eligible(st, "save")
	if why:
		frappe.throw(_("Results cannot be changed: the test {0}").format(why), title=_("Lab rule"))
	if st.route == "Outsourced":
		doc.hmis_result_mode = C.guard(L.result_mode, before.hmis_result_mode, "Entry")
	if st.status == L.RECEIVED:  # LAB-007: entry opened without Proceed to Result
		C.event("PROCEED_SKIPPED", "Lab Test", doc.name, sample=doc.hmis_sample, lab_test=doc.name)
	doc.hmis_lab_status, doc.hmis_verified_levels = L.status_after(st, "save")
	doc.hmis_verifications = ""
	frappe.flags.hmis_lab_saved = doc.name


def after_save(doc, method=None):
	if frappe.flags.get("hmis_lab_saved") == doc.name:
		frappe.flags.hmis_lab_saved = None
		C.event("RESULT_SAVED", "Lab Test", doc.name, sample=doc.hmis_sample, lab_test=doc.name, details={"version": doc.hmis_version})


def _load(names):
	names = frappe.parse_json(names) if isinstance(names, str) else list(names)
	return [frappe.get_doc("Lab Test", n) for n in names]


def _check_fresh(lt, seen_modified):
	"""LAB-009: act only on the values stored; a stale screen must reload/save first."""
	if seen_modified and str(get_datetime(seen_modified)) != str(get_datetime(lt.modified)):
		return "has changes not on your screen (or unsaved edits); reload and save first"
	return None


def _apply(names, action, roles, what, seen=None, unsaved=None, **kw):
	C.need(roles, what)
	seen = frappe.parse_json(seen) if isinstance(seen, str) else (seen or {})
	unsaved = set(frappe.parse_json(unsaved) if isinstance(unsaved, str) else (unsaved or []))
	done, skipped = [], {}
	for lt in _load(names):
		why = _check_fresh(lt, seen.get(lt.name)) or L.eligible(state(lt, lt.name in unsaved), action)
		if why:
			skipped[lt.name] = why
			continue
		_do(lt, action, **kw)
		done.append(lt.name)
	return {"done": done, "skipped": skipped}


def _do(lt, action, **kw):
	st = state(lt)
	new_status, verified = L.status_after(st, action)
	values = {"hmis_lab_status": new_status, "hmis_verified_levels": verified}
	details = {}
	if action == "load":
		values["hmis_analyser"] = kw.get("analyser")
		details["analyser"] = kw.get("analyser")
	elif action == "verify":
		values["hmis_verifications"] = ((lt.hmis_verifications or "") + f"\nL{verified}: {frappe.session.user} {now_datetime()}").strip()
		if verified == st.verify_levels:
			prac = frappe.db.get_value("Healthcare Practitioner", {"user_id": frappe.session.user}, "name")
			if prac:
				values["hmis_authorising_practitioner"] = prac
	elif action == "send_back":
		if not (kw.get("reason") or "").strip():
			frappe.throw(_("Send back needs a reason"))
		values["hmis_verifications"] = ""
		details["reason"] = kw.get("reason")
	elif action == "amend":
		C.guard(L.amend_check, kw.get("addendum"))
		values.update({"hmis_version": cint(lt.hmis_version) + 1, "hmis_addendum": kw.get("addendum"), "hmis_verifications": "", "hmis_cosigned_by": None})
		details["addendum"] = kw.get("addendum")
	elif action == "release":
		return _release(lt, verified)
	elif action == "cancel":
		details["reason"] = kw.get("reason")
	lt.db_set(values)
	C.event({"load": "LOADED_TO_RUN", "verify": f"VERIFIED_L{verified}", "send_back": "SENT_BACK", "amend": "AMENDED", "cancel": "CANCELLED"}[action],
		"Lab Test", lt.name, sample=lt.hmis_sample, lab_test=lt.name, details=details or None)
	if action == "cancel" and lt.hmis_request:
		frappe.db.set_value("HMIS Lab Request", lt.hmis_request, "status", "Cancelled")


def _release(lt, verified):
	version = cint(lt.hmis_version) or 1
	cosign_role = C.settings().amend_cosign_role or "HMIS Medical Superintendent"
	if L.release_needs_cosign(version) and not lt.hmis_cosigned_by:
		if cosign_role in frappe.get_roles() or frappe.session.user == "Administrator":
			lt.db_set("hmis_cosigned_by", frappe.session.user)
		else:
			frappe.throw(_("An amended result needs a co-sign by {0} before release").format(cosign_role), title=_("Co-sign needed"))
	for old in frappe.get_all("HMIS Lab Result Version", filters={"lab_test": lt.name, "status": "Released"}, pluck="name"):
		frappe.db.set_value("HMIS Lab Result Version", old, "status", "Superseded")
	lt.reload()
	frappe.get_doc({"doctype": "HMIS Lab Result Version", "lab_test": lt.name, "version": version, "status": "Released", "released_by": frappe.session.user,
		"released_on": now_datetime(), "cosigned_by": lt.hmis_cosigned_by, "signatory": lt.get("hmis_authorising_practitioner"),
		"addendum": lt.hmis_addendum if version > 1 else None, "result_mode": lt.hmis_result_mode, "external_report": lt.hmis_external_report,
		"results_json": json.dumps(_results(lt), default=str), "verifications": lt.hmis_verifications}).insert(ignore_permissions=True)
	lt.db_set({"hmis_lab_status": L.RELEASED, "hmis_verified_levels": verified})
	if lt.docstatus == 0:
		lt.reload()
		lt.flags.ignore_permissions = True
		lt.flags.hmis_lab_internal = True
		lt.submit()
	C.event("RELEASED" if version == 1 else "AMENDED_RELEASED", "Lab Test", lt.name, sample=lt.hmis_sample, lab_test=lt.name,
		details={"version": version, "cosigned_by": lt.hmis_cosigned_by})
	if version > 1:
		_notify_amended(lt)


def _notify_amended(lt):
	user = lt.practitioner and frappe.db.get_value("Healthcare Practitioner", lt.practitioner, "user_id")
	if user:
		frappe.get_doc({"doctype": "Notification Log", "for_user": user, "type": "Alert", "document_type": "Lab Test", "document_name": lt.name,
			"subject": _("Amended lab report released: {0} for {1}").format(lt.lab_test_name or lt.template, lt.patient_name)}).insert(ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def load(tests, analyser=None):
	return _apply(tests, "load", C.ROLE_TECH, _("load tests to a run"), analyser=analyser)


@frappe.whitelist(methods=["POST"])
def verify(tests, seen=None, unsaved=None):
	return _apply(tests, "verify", C.ROLE_TECH, _("verify results"), seen=seen, unsaved=unsaved)


@frappe.whitelist(methods=["POST"])
def send_back(tests, reason):
	return _apply(tests, "send_back", C.ROLE_TECH, _("send results back"), reason=reason)


@frappe.whitelist(methods=["POST"])
def release(tests, seen=None, unsaved=None):
	return _apply(tests, "release", C.ROLE_RELEASE, _("release results"), seen=seen, unsaved=unsaved)


@frappe.whitelist(methods=["POST"])
def amend(tests, addendum):
	return _apply(tests, "amend", C.ROLE_RELEASE, _("amend released results"), addendum=addendum)


@frappe.whitelist(methods=["POST"])
def cancel(tests, reason=None):
	return _apply(tests, "cancel", C.ROLE_TECH, _("cancel tests"), reason=reason)


# --------------------------------------------------------------------------- outsourced (LAB-008, LAB-013)


@frappe.whitelist()
def outsourced_list(status="Pending", patient=None, from_date=None, to_date=None):
	C.need(C.ROLE_OUTSOURCE, _("see outsourced investigations"))
	flt = {"hmis_route": "Outsourced", "hmis_lab_status": L.OUT_PENDING if status == "Pending" else ("in", [L.OUT_SENT, L.OUT_RESULT])}
	if patient:
		flt["patient"] = patient
	if from_date and to_date:
		flt["creation"] = ("between", [from_date, to_date + " 23:59:59"])
	return frappe.get_all("Lab Test", filters=flt, fields=["name", "patient", "patient_name", "lab_test_name", "template", "hmis_sample", "hmis_bill",
		"hmis_lab_status", "hmis_external_lab", "hmis_expected_date", "hmis_sent_on", "creation"], order_by="creation asc", limit=500)


@frappe.whitelist(methods=["POST"])
def mark_outsourced(tests, external_lab, expected_date=None, remarks=None):
	"""Send tests (from any orders) to one external centre in one action."""
	if not external_lab:
		frappe.throw(_("Choose the external centre"))
	C.need(C.ROLE_OUTSOURCE, _("send tests to an external lab"))
	done, skipped = [], {}
	for lt in _load(tests):
		why = L.eligible(state(lt), "mark_outsourced")
		if why:
			skipped[lt.name] = why
			continue
		lt.db_set({"hmis_lab_status": L.OUT_SENT, "hmis_external_lab": external_lab, "hmis_expected_date": expected_date, "hmis_outsource_remarks": remarks,
			"hmis_sent_on": now_datetime()})
		C.event("SENT_TO_CENTRE", "Lab Test", lt.name, sample=lt.hmis_sample, lab_test=lt.name,
			details={"centre": external_lab, "expected": expected_date, "remarks": remarks})
		done.append(lt.name)
	return {"done": done, "skipped": skipped}


@frappe.whitelist(methods=["POST"])
def upload_result(test, file_url):
	"""Outsourced: attach the centre's report (PDF or image, up to 15 MB); then typed entry is closed."""
	C.need(C.ROLE_OUTSOURCE, _("upload external reports"))
	lt = frappe.get_doc("Lab Test", test)
	why = L.eligible(state(lt), "save")
	if why or lt.hmis_route != "Outsourced":
		frappe.throw(_("Upload is not possible: the test {0}").format(why or _("is not outsourced")))
	f = frappe.get_doc("File", {"file_url": file_url})
	C.guard(L.check_upload, f.file_name, cint(f.file_size))
	if _has_results(lt) and not lt.hmis_external_report:
		C.guard(L.result_mode, "Entry", "Upload")
	mode = C.guard(L.result_mode, lt.hmis_result_mode, "Upload")
	status, _v = L.status_after(state(lt), "save")
	lt.db_set({"hmis_external_report": file_url, "hmis_result_mode": mode, "hmis_lab_status": status, "hmis_verified_levels": 0, "hmis_verifications": ""})
	C.event("RESULT_UPLOADED", "Lab Test", lt.name, sample=lt.hmis_sample, lab_test=lt.name, details={"file": file_url})


@frappe.whitelist(methods=["POST"])
def clear_result_mode(test):
	"""Remove the upload (or an entry with no values) so the other option is offered again."""
	C.need(C.ROLE_OUTSOURCE, _("change the result option"))
	lt = frappe.get_doc("Lab Test", test)
	if lt.hmis_lab_status in (L.RELEASED,):
		frappe.throw(_("A released result is changed by Amend"))
	if lt.hmis_result_mode == "Entry" and any(row.get("result_value") for row in lt.get("normal_test_items") or []):
		frappe.throw(_("Clear the typed results first"))
	lt.db_set({"hmis_external_report": None, "hmis_result_mode": None})


# --------------------------------------------------------------------------- worklist, summaries, print


@frappe.whitelist()
def worklist(status=None, section=None, analyser=None, patient=None, bill=None, sample=None, number=None, limit=300):
	"""Lab Tests view: one row per test; scanning a sample lists its tests with their own statuses."""
	C.need(C.ROLE_TECH + C.ROLE_RECEIVE, _("see the lab tests"))
	flt = {"hmis_lab_status": ("is", "set")}
	if status:
		flt["hmis_lab_status"] = status
	else:
		flt["hmis_lab_status"] = ("not in", [L.RELEASED, L.CANCELLED])
	for k, v in (("department", section), ("hmis_analyser", analyser), ("patient", patient), ("hmis_bill", bill), ("hmis_sample", sample), ("name", number)):
		if v:
			flt[k] = v
	if sample or bill or number:
		flt.pop("hmis_lab_status", None) if not status else None
	rows = frappe.get_all("Lab Test", filters=flt, fields=["name", "lab_test_name", "template", "patient", "patient_name", "hmis_bill", "hmis_sample",
		"department", "hmis_analyser", "hmis_lab_status", "hmis_route", "hmis_version", "hmis_verified_levels", "hmis_verify_levels", "creation", "modified"],
		order_by="creation asc", limit=cint(limit) or 300)
	tat = {}
	for r in rows:
		if r.template not in tat:
			tat[r.template] = cint(frappe.get_cached_value("Lab Test Template", r.template, "hmis_tat_minutes"))
		received = frappe.db.get_value("HMIS Lab Sample", r.hmis_sample, "received_on") if r.hmis_sample else None
		r.tat_minutes = tat[r.template]
		r.overdue = bool(received and tat[r.template] and L.is_overdue(get_datetime(received), tat[r.template], now_datetime()) and r.hmis_lab_status not in (L.RELEASED, L.CANCELLED))
	return rows


def _statuses_for(flt):
	reqs = frappe.get_all("HMIS Lab Request", filters=flt, fields=["status", "lab_test"])
	out = []
	for r in reqs:
		if r.lab_test:
			out.append(frappe.db.get_value("Lab Test", r.lab_test, "hmis_lab_status") or r.status)
		else:
			out.append(r.status)
	return out


@frappe.whitelist()
def bill_summary(bill):
	"""'3 tests: 1 released, 1 in run, 1 awaiting sample' - built from the tests, never stored on the bill."""
	return L.summary(_statuses_for({"bill": bill}))


@frappe.whitelist()
def admission_summary(admission):
	return L.summary(_statuses_for({"admission": admission}))


def released_version(lab_test):
	"""Latest released version (an amendment in progress keeps printing the released one)."""
	v = frappe.get_all("HMIS Lab Result Version", filters={"lab_test": lab_test, "status": "Released"}, fields=["*"], order_by="version desc", limit=1)
	if not v:
		return None
	v = v[0]
	v.results = json.loads(v.results_json or "{}")
	v.amended = cint(v.version) > 1
	return v


@frappe.whitelist()
def print_selection(tests):
	"""Report Print: only the selected, released tests; uploaded external reports print on their own (LAB-010/014/015)."""
	C.need(C.ROLE_TECH + C.ROLE_RECEIVE + ("Physician", "HMIS Billing"), _("print lab reports"))
	docs = _load(tests)
	items = [L.PrintItem(d.name, d.hmis_lab_status or "", d.hmis_route or "In-house", d.hmis_result_mode) for d in docs]
	combined, separate, skipped = L.print_plan(items)
	files = {d.name: frappe.db.get_value("HMIS Lab Result Version", {"lab_test": d.name, "status": "Released"}, "external_report") for d in docs if d.name in separate}
	return {"combined": combined, "separate": [{"lab_test": n, "file": files.get(n)} for n in separate], "skipped": skipped}


@frappe.whitelist()
def report_html(tests):
	"""Combined report of the selected released tests; the header repeats on every page."""
	C.need(C.ROLE_TECH + C.ROLE_RECEIVE + ("Physician", "HMIS Billing"), _("print lab reports"))
	names = frappe.parse_json(tests)
	docs = [frappe.get_doc("Lab Test", n) for n in names]
	combined, _sep, _skip = L.print_plan([L.PrintItem(d.name, d.hmis_lab_status or "", d.hmis_route or "In-house", d.hmis_result_mode) for d in docs])
	rows = []
	for d in docs:
		if d.name in combined:
			v = released_version(d.name)
			if v:
				rows.append({"doc": d, "version": v})
	if not rows:
		frappe.throw(_("Nothing to print: select released tests"))
	return frappe.render_template("hmis/templates/lab/report.html", {"rows": rows, "patient": frappe.get_doc("Patient", rows[0]["doc"].patient),
		"company": rows[0]["doc"].company, "section_new_page": cint(C.settings().print_section_new_page), "printed_on": now_datetime()})
