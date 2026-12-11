"""Discharge: nurse/consultant start, configurable clearances, the discharge
summary (template driven, configurable authors), bill lock, reversal and the
gate pass."""

from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, now_datetime

from hmis.engine import inpatient as I
from hmis.ip import beds as B
from hmis.ip import billing
from hmis.ip.admission import care_roles_of
from hmis.ip.settings import lines, num

DEFAULT_CLEARANCES = [
	("Pharmacy", "HMIS Pharmacist", 1, 10, "Pharmacy returns"),
	("Pending Orders", "Physician", 1, 20, "Pending orders"),
	("Discharge Medicines", "HMIS Pharmacist", 1, 30, "Discharge medicines"),
	("Nursing", "HMIS Nurse", 1, 40, None),
	("Insurance Desk", "HMIS Billing", 0, 50, "SHA documents"),
]


def seed_clearances():
	for name, role, mand, seq, auto in DEFAULT_CLEARANCES:
		if frappe.db.exists("HMIS Clearance Type", name) and frappe.db.get_value("HMIS Clearance Type", name, "creation") == frappe.db.get_value("HMIS Clearance Type", name, "modified"):
			frappe.db.set_value("HMIS Clearance Type", name, "company", None, update_modified=False)
		if not frappe.db.exists("HMIS Clearance Type", name):
			d = frappe.get_doc({"doctype": "HMIS Clearance Type", "clearance_name": name, "department_role": role, "mandatory": mand,
				"sequence": seq, "auto_check": auto, "enabled": 1}).insert(ignore_permissions=True)
			d.db_set("company", None)  # all sites (a user default company must not narrow the seed)


# ------------------------------------------------------------------ start
@frappe.whitelist(methods=["POST"])
def initiate(admission, discharge_type="Normal", fit=1, note=None):
	adm = frappe.get_doc("HMIS Admission", admission)
	adm.check_permission("write")
	if adm.status != "Admitted":
		frappe.throw(_("Admission is {0}").format(adm.status))
	if discharge_type == "Deceased" and not cint(adm.death_notification):
		pass  # recorded now, the gate pass will require the death notification
	now = now_datetime()
	adm.status = "Discharge Initiated"
	adm.discharge_type = discharge_type
	adm.fit_for_discharge = cint(fit) or discharge_type in ("Against Medical Advice", "Deceased", "Absconded")
	adm.discharge_initiated_by = frappe.session.user
	adm.discharge_initiated_on = now
	adm.save()
	B.set_status(adm.bed, "Discharge Pending", adm.name)
	if not frappe.db.exists("HMIS Discharge Clearance", {"admission": adm.name}):
		for ct in frappe.get_all("HMIS Clearance Type", filters={"enabled": 1}, fields=["name", "department_role", "mandatory", "company", "visit_types"], order_by="sequence"):
			if ct.company and ct.company != adm.company:
				continue
			if ct.visit_types and adm.visit_type not in [x.strip() for x in ct.visit_types.split(",")]:
				continue
			frappe.get_doc({"doctype": "HMIS Discharge Clearance", "admission": adm.name, "clearance_type": ct.name, "department_role": ct.department_role,
				"mandatory": ct.mandatory, "status": "Pending"}).insert(ignore_permissions=True)
	else:
		frappe.db.sql("update `tabHMIS Discharge Clearance` set status='Pending', cleared_by=null, cleared_on=null where admission=%s", adm.name)
	ensure_summary(adm)
	if note:
		adm.add_comment("Info", note)
	run_auto_checks(adm.name)
	return status(adm.name)


# ------------------------------------------------------------------ clearances
def _auto_ok(check, adm):
	from hmis.ip.medication import return_window

	if check == "Pharmacy returns":
		return not return_window(adm.name)
	if check == "Pending orders":
		for dt, closed in (("Lab Test", ("Completed", "Approved", "Rejected", "Cancelled")), ("Clinical Procedure", ("Completed", "Cancelled"))):
			if frappe.db.exists("DocType", dt) and frappe.db.count(dt, {"patient": adm.patient, "docstatus": 0, "creation": [">=", adm.admitted_on or adm.creation]}):
				return False
		return True
	if check == "Discharge medicines":
		return bool(frappe.db.exists("HMIS Discharge Summary", {"admission": adm.name}))
	if check == "SHA documents":
		v = adm.visit and frappe.db.get_value("Patient Visit", adm.visit, "sha_claim")
		return not v or frappe.db.get_value("SHA Claim", v, "status") in ("Previewed", "Submitted", "Partially Discharged")
	return False


def run_auto_checks(admission):
	adm = frappe.get_doc("HMIS Admission", admission)
	for c in frappe.get_all("HMIS Discharge Clearance", filters={"admission": admission, "status": "Pending"}, fields=["name", "clearance_type"]):
		check = frappe.db.get_value("HMIS Clearance Type", c.clearance_type, "auto_check")
		if check and check != "Discharge medicines" and _auto_ok(check, adm):
			frappe.db.set_value("HMIS Discharge Clearance", c.name, {"status": "Cleared", "cleared_by": "Administrator", "cleared_on": now_datetime(),
				"remarks": _("Cleared automatically: {0}").format(check)})


@frappe.whitelist(methods=["POST"])
def clear(clearance, remarks=None, waive=0):
	c = frappe.get_doc("HMIS Discharge Clearance", clearance)
	roles = set(frappe.get_roles())
	if c.department_role and c.department_role not in roles and "System Manager" not in roles:
		frappe.throw(_("Only {0} can clear {1}").format(c.department_role, c.clearance_type), frappe.PermissionError)
	if cint(waive) and cint(c.mandatory):
		frappe.throw(_("{0} is mandatory and cannot be waived").format(c.clearance_type))
	check = frappe.db.get_value("HMIS Clearance Type", c.clearance_type, "auto_check")
	if check and not cint(waive) and not _auto_ok(check, frappe.get_doc("HMIS Admission", c.admission)):
		frappe.throw(_("{0} is not done yet: {1}").format(c.clearance_type, check))
	c.db_set({"status": "Waived" if cint(waive) else "Cleared", "cleared_by": frappe.session.user, "cleared_on": now_datetime(), "remarks": remarks})
	return status(c.admission)


@frappe.whitelist()
def status(admission):
	adm = frappe.get_doc("HMIS Admission", admission)
	cl = frappe.get_all("HMIS Discharge Clearance", filters={"admission": admission}, fields=["name", "clearance_type", "status", "mandatory", "cleared_by", "cleared_on", "department_role"])
	signed = bool(adm.discharge_summary and frappe.db.get_value("HMIS Discharge Summary", adm.discharge_summary, "status") == "Signed")
	missing = I.discharge_ready([I.Clearance(c.clearance_type, c.status, bool(c.mandatory)) for c in cl], signed)
	if not missing and adm.status == "Discharge Initiated":
		adm.db_set("status", "Ready for Billing")
		adm.status = "Ready for Billing"
	return {"status": adm.status, "clearances": cl, "summary": adm.discharge_summary, "summary_signed": signed, "missing": missing}


# ------------------------------------------------------------------ summary
def _template_for(adm, prac=None):
	dept = adm.medical_department
	if dept:
		t = frappe.db.get_value("Medical Department", dept, "hmis_discharge_template")
		if t:
			return t
	for t in frappe.get_all("HMIS Discharge Summary Template", filters={"enabled": 1}, fields=["name", "is_default"], order_by="is_default desc"):
		depts = frappe.get_all("HMIS Department Link", filters={"parent": t.name, "parenttype": "HMIS Discharge Summary Template"}, pluck="medical_department")
		pracs = frappe.get_all("HMIS Practitioner Link", filters={"parent": t.name, "parenttype": "HMIS Discharge Summary Template"}, pluck="practitioner")
		if (not depts or dept in depts) and (not pracs or prac in pracs):
			return t.name
	return None


def ensure_summary(adm):
	if adm.discharge_summary:
		return adm.discharge_summary
	t = _template_for(adm)
	if not t:
		seed_summary_template()
		t = "Standard Discharge Summary"
	ds = frappe.get_doc({"doctype": "HMIS Discharge Summary", "admission": adm.name, "patient": adm.patient, "template": t, "status": "Draft"})
	for s in frappe.get_doc("HMIS Discharge Summary Template", t).sections:
		ds.append("sections", {"title": s.title, "section_type": s.section_type, "required": s.required, "content": prefill(adm, s)})
	ds.insert(ignore_permissions=True)
	adm.db_set("discharge_summary", ds.name)
	return ds.name


def seed_summary_template():
	if frappe.db.exists("HMIS Discharge Summary Template", "Standard Discharge Summary"):
		return
	secs = [("Diagnoses", "Diagnoses", 1), ("Presenting complaint and history", "Text", 1), ("Course in hospital", "Text", 1),
		("Procedures", "Procedures", 0), ("Key results", "Results", 0), ("Condition at discharge", "Condition at Discharge", 1),
		("Discharge medicines", "Discharge Medications", 1), ("Medicines given in hospital", "Current Prescription", 0), ("Follow-up", "Follow-up", 1)]
	frappe.get_doc({"doctype": "HMIS Discharge Summary Template", "template_name": "Standard Discharge Summary", "is_default": 1, "enabled": 1,
		"sections": [{"title": t, "section_type": k, "required": r} for t, k, r in secs]}).insert(ignore_permissions=True)


def _ul(items):
	items = [frappe.utils.escape_html(str(x)) for x in items if x]
	return "<ul>" + "".join(f"<li>{x}</li>" for x in items) + "</ul>" if items else ""


def prefill(adm, sec):
	"""Starting content from the record; the doctor edits it."""
	k = sec.section_type
	since = adm.admitted_on or adm.creation
	if k == "Text":
		return sec.default_text or ""
	if k == "Diagnoses":
		rows = []
		if frappe.db.exists("DocType", "HMIS Encounter Diagnosis"):
			rows = frappe.db.sql("""select distinct d.icd11_code, d.diagnosis_title from `tabHMIS Encounter Diagnosis` d join `tabPatient Encounter` e on e.name=d.parent
				where e.patient=%s and e.creation>=%s""", (adm.patient, since), as_dict=True)
		return _ul([f"{r.icd11_code} {r.diagnosis_title}" for r in rows] or [adm.provisional_diagnosis])
	if k in ("Current Prescription", "Historic Prescriptions"):
		f = {"admission": adm.name} if k == "Current Prescription" else {"patient": adm.patient, "admission": ["!=", adm.name]}
		rows = frappe.get_all("HMIS IP Medication Order", filters=f, fields=["item_code", "dose", "dose_uom", "route", "frequency", "status"], order_by="creation desc", limit=50)
		return _ul([f"{r.item_code} {r.dose:g} {r.dose_uom or ''} {r.route} {r.frequency} ({r.status})" for r in rows])
	if k == "Discharge Medications":
		return sec.default_text or ""
	if k == "Procedures" and frappe.db.exists("DocType", "Clinical Procedure"):
		rows = frappe.get_all("Clinical Procedure", filters={"patient": adm.patient, "creation": [">=", since]}, fields=["procedure_template", "start_date"])
		return _ul([f"{r.procedure_template} {r.start_date or ''}" for r in rows])
	if k == "Results" and frappe.db.exists("DocType", "Lab Test"):
		rows = frappe.get_all("Lab Test", filters={"patient": adm.patient, "creation": [">=", since], "docstatus": 1}, fields=["lab_test_name", "result_date"])
		pocs = frappe.get_all("HMIS Bedside Test", filters={"admission": adm.name}, fields=["test_item", "result", "unit"])
		return _ul([f"{r.lab_test_name} ({r.result_date or ''})" for r in rows] + [f"{p.test_item}: {p.result} {p.unit or ''}" for p in pocs])
	if k == "Vitals":
		last = frappe.get_all("Vital Signs", filters={"patient": adm.patient}, fields=["temperature", "pulse", "bp", "respiratory_rate"], order_by="creation desc", limit=1)
		return _ul([f"T {v.temperature} P {v.pulse} BP {v.bp} RR {v.respiratory_rate}" for v in last])
	if k == "Form" and sec.form_template:
		r = frappe.get_all("HMIS Form Response", filters={"admission": adm.name, "template": sec.form_template}, fields=["score", "band", "recorded_on"], order_by="recorded_on desc", limit=1)
		return _ul([f"{sec.form_template}: {x.score} {x.band or ''} ({x.recorded_on})" for x in r])
	return sec.default_text or ""


@frappe.whitelist(methods=["POST"])
def refresh_section(summary, idx):
	ds = frappe.get_doc("HMIS Discharge Summary", summary)
	_check_summary_rights(ds, sign=False)
	adm = frappe.get_doc("HMIS Admission", ds.admission)
	row = ds.sections[int(idx) - 1]
	t = next((s for s in frappe.get_doc("HMIS Discharge Summary Template", ds.template).sections if s.title == row.title), None)
	if t:
		row.content = prefill(adm, t)
		ds.flags.ignore_permissions = True
		ds.save()
	return row.content


def _check_summary_rights(ds, sign):
	adm = frappe.get_doc("HMIS Admission", ds.admission)
	roles = care_roles_of(adm)
	may_draft, may_sign = I.summary_rights(roles, set(lines("summary_draft_roles")), set(lines("summary_sign_roles")))
	if frappe.session.user == "Administrator" or "System Manager" in frappe.get_roles():
		return
	if sign and not may_sign:
		frappe.throw(_("Your care-team role ({0}) may not sign the discharge summary").format(", ".join(roles) or _("none")), frappe.PermissionError)
	if not sign and not may_draft:
		frappe.throw(_("Your care-team role ({0}) may not write the discharge summary").format(", ".join(roles) or _("none")), frappe.PermissionError)


def summary_validate(doc, method=None):
	if doc.is_new():
		doc.drafted_by = frappe.session.user
		return
	before = doc.get_doc_before_save()
	if before and before.status == "Signed" and doc.status == "Signed":
		changed = [s.content for s in before.sections] != [s.content for s in doc.sections]
		if changed:
			frappe.throw(_("A signed summary cannot be changed; reverse the discharge to edit it"))
	if before and [s.content for s in before.sections] != [s.content for s in doc.sections]:
		_check_summary_rights(doc, sign=False)


@frappe.whitelist(methods=["POST"])
def sign_summary(summary):
	ds = frappe.get_doc("HMIS Discharge Summary", summary)
	_check_summary_rights(ds, sign=True)
	empty = [s.title for s in ds.sections if cint(s.required) and not frappe.utils.strip_html(s.content or "").strip() and not s.attachment]
	if empty:
		frappe.throw(_("Fill these sections before signing: {0}").format(", ".join(empty)))
	ds.db_set({"status": "Signed", "signed_by": frappe.session.user, "signed_on": now_datetime(),
		"signed_practitioner": frappe.db.get_value("Healthcare Practitioner", {"user_id": frappe.session.user}, "name")})
	for c in frappe.get_all("HMIS Discharge Clearance", filters={"admission": ds.admission, "status": "Pending"}, fields=["name", "clearance_type"]):
		if frappe.db.get_value("HMIS Clearance Type", c.clearance_type, "auto_check") == "Discharge medicines":
			pass  # pharmacy still confirms the medicines were dispensed
	return status(ds.admission)


# ------------------------------------------------------------------ bill lock
@frappe.whitelist(methods=["POST"])
def lock_bill(admission):
	frappe.only_for(("HMIS Billing", "System Manager"))
	adm = frappe.get_doc("HMIS Admission", admission)
	st = status(admission)
	if st["status"] != "Ready for Billing":
		frappe.throw(_("Not ready for billing: {0}").format(", ".join(st["missing"]) or adm.status))
	now = now_datetime()
	for h in adm.bed_history:
		if not h.end:
			h.end = now
	adm.save()
	billing.post_room_charges(adm, until=now)
	adm.reload()
	adm.db_set({"bill_locked": 1, "status": "Bill Locked", "discharged_on": now})
	billing.refresh_totals(adm.name)
	from hmis.share.accrual import accrue_admission

	accrue_admission(adm)  # doctor share lines for the finalised inpatient bill
	from hmis.finance import common as FC
	from hmis.finance.ip_invoice import make_invoices

	invoices = FC.as_system(make_invoices, frappe.get_doc("HMIS Admission", admission))
	out = billing.interim_bill(admission)
	out["invoices"] = invoices
	out["balance_due"] = round(flt(frappe.db.get_value("Sales Invoice", invoices["patient"], "outstanding_amount")), 2) if invoices.get("patient") else out["balance_due"]
	return out


# ------------------------------------------------------------------ gate pass
def gate_facts(adm):
	bill = billing.interim_bill(adm.name) if adm.status in ("Bill Locked", "Discharged") else {"balance_due": 0}
	if adm.get("patient_invoice"):  # final invoice made: what is still owed on it
		bill["balance_due"] = flt(frappe.db.get_value("Sales Invoice", adm.patient_invoice, "outstanding_amount"))
	signed = bool(adm.discharge_summary and frappe.db.get_value("HMIS Discharge Summary", adm.discharge_summary, "status") == "Signed")
	meds = frappe.db.get_value("HMIS Discharge Clearance", {"admission": adm.name, "clearance_type": "Discharge Medicines"}, "status")
	return I.GatePassFacts(
		balance_due=Decimal(str(max(0, flt(bill.get("balance_due"))))), payer_approved=True, bill_locked=bool(cint(adm.bill_locked)),
		fit_or_ama=bool(cint(adm.fit_for_discharge)) or adm.discharge_type in ("Against Medical Advice", "Absconded"),
		summary_signed=signed, meds_received=meds in (None, "Cleared", "Waived"), refund_pending=billing.refund_pending(adm.name),
		wristband_removed=True, deceased=adm.discharge_type == "Deceased", death_notification=bool(cint(adm.death_notification)))


@frappe.whitelist(methods=["POST"])
def issue_gate_pass(admission, wristband_removed=0):
	adm = frappe.get_doc("HMIS Admission", admission)
	frappe.has_permission("HMIS Gate Pass", "create", throw=True)
	f = gate_facts(adm)
	f.wristband_removed = bool(cint(wristband_removed))
	items = I.gate_pass_checklist(f, lines("gate_pass_items") or None)
	failed = [label for _k, label, ok in items if not ok]
	if failed:
		frappe.throw(_("Gate pass checklist not complete:") + "<br>" + "<br>".join(failed), title=_("Cannot issue gate pass"))
	gp = frappe.get_doc({"doctype": "HMIS Gate Pass", "admission": adm.name, "issued_by": frappe.session.user, "status": "Issued",
		"pass_type": "Body Release" if f.deceased else "Patient", "checklist": [{"check": k, "label": l, "ok": int(ok)} for k, l, ok in items]})
	gp.insert(ignore_permissions=True)
	adm.db_set({"gate_pass": gp.name})
	return gp.name


@frappe.whitelist(methods=["POST"])
def scan_gate_pass(gate_pass):
	"""Security at the gate: the patient leaves, the bed goes to housekeeping."""
	frappe.only_for(("HMIS Security", "HMIS Nurse", "HMIS Billing", "System Manager"))
	gp = frappe.get_doc("HMIS Gate Pass", gate_pass)
	if gp.status != "Issued":
		frappe.throw(_("Gate pass is {0}").format(gp.status))
	adm = frappe.get_doc("HMIS Admission", gp.admission)
	now = now_datetime()
	gp.db_set({"status": "Used", "used_on": now, "scanned_by": frappe.session.user})
	adm.db_set({"status": "Discharged", "discharged_on": adm.discharged_on or now})
	if adm.bed:
		B.vacate(adm.bed, adm.name)
	return "Discharged"


# ------------------------------------------------------------------ reversal
@frappe.whitelist(methods=["POST"])
def reverse(admission, reason, approval=None):
	adm = frappe.get_doc("HMIS Admission", admission)
	adm.check_permission("write")
	if not reason:
		frappe.throw(_("Give the reason for reversing the discharge"))
	if adm.status not in ("Discharge Initiated", "Ready for Billing", "Bill Locked", "Discharged"):
		frappe.throw(_("Admission is {0}").format(adm.status))
	used = frappe.db.get_value("HMIS Gate Pass", adm.gate_pass, "used_on") if adm.gate_pass else None
	approved = bool(approval and frappe.db.get_value("HMIS Approval Request", {"name": approval, "request_type": "Reversal", "status": "Approved", "admission": adm.name}))
	ok, why = I.can_reverse_discharge(get_datetime(used) if used else None, now_datetime(), num("reversal_window_hours", 6), approved)
	if not ok:
		frappe.throw(why)
	now = now_datetime()
	if adm.gate_pass:
		frappe.db.set_value("HMIS Gate Pass", adm.gate_pass, "status", "Cancelled")
	cur = B.status_of(adm.bed) if adm.bed else None
	if cur == "Discharge Pending":
		B.set_status(adm.bed, "Occupied", adm.name)
	elif cur != "Occupied":
		holder = frappe.db.get_value("Healthcare Service Unit", adm.bed, "hmis_admission") if adm.bed else None
		if not adm.bed or (holder and holder != adm.name) or cur in ("Reserved", "Blocked"):
			frappe.throw(_("The bed is no longer free: reserve a new bed for this patient first"))
		# reversal is the one path allowed to bring a vacated bed straight back
		frappe.db.set_value("Healthcare Service Unit", adm.bed, {"hmis_bed_status": "Occupied", "hmis_admission": adm.name})
		frappe.db.sql("update `tabHMIS Housekeeping Task` set status='Done' where admission=%s and bed=%s and status!='Done'", (adm.name, adm.bed))
		adm.append("bed_history", {"service_unit": adm.bed, "room_type": adm.room_type, "nursing_station": adm.nursing_station, "start": now, "reason": "Discharge reversed"})
	if adm.discharge_summary and frappe.db.get_value("HMIS Discharge Summary", adm.discharge_summary, "status") == "Signed":
		frappe.db.set_value("HMIS Discharge Summary", adm.discharge_summary, "status", "Draft")
	from hmis.share.accrual import reverse_source

	reverse_source("HMIS Admission", adm.name, _("Discharge reversed: {0}").format(reason))
	if adm.patient_invoice or adm.payer_invoices:
		from hmis.finance import common as FC
		from hmis.finance.ip_invoice import undo_invoices

		FC.as_system(undo_invoices, adm, reason)
		adm.patient_invoice = adm.payer_invoices = None
	adm.status = "Admitted"
	adm.bill_locked = 0
	adm.discharged_on = None
	adm.gate_pass = None
	adm.reversals = cint(adm.reversals) + 1
	adm.flags.ignore_permissions = True
	adm.save()
	frappe.db.sql("update `tabHMIS Discharge Clearance` set status='Pending' where admission=%s", adm.name)
	adm.add_comment("Info", _("Discharge reversed: {0}").format(reason))
	if adm.visit and frappe.db.get_value("Patient Visit", adm.visit, "sha_claim"):
		claim = frappe.db.get_value("Patient Visit", adm.visit, "sha_claim")
		if frappe.db.get_value("SHA Claim", claim, "status") in ("Submitted", "Partially Discharged"):
			frappe.get_doc({"doctype": "ToDo", "description": _("Discharge of {0} was reversed after the SHA claim {1} was sent: contact SHA").format(adm.name, claim),
				"reference_type": "SHA Claim", "reference_name": claim, "role": "HMIS Billing"}).insert(ignore_permissions=True)
	return adm.status
