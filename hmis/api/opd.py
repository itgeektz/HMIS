"""OPD end to end: walk-in and appointment registration, consultation fee, visit bill, payment,
closing the visit, and the OPD desk worklist.

Statuses of a Patient Visit:
Booked → Registered → Awaiting Vitals → Ready for Consultation → In Consultation → Orders Pending → Completed
(Cancelled from any open status). Vitals move Awaiting Vitals → Ready (hmis.events.vital_signs); submitting the
encounter moves to Orders Pending or Completed (hmis.events.patient_encounter).
"""

import frappe
from frappe import _
from frappe.utils import add_days, cint, flt, get_datetime, getdate, now_datetime, nowdate

OPEN = ("Booked", "Registered", "Awaiting Vitals", "Ready for Consultation", "In Consultation", "Orders Pending")
DESK_ROLES = ("HMIS Front Desk", "HMIS Nurse", "Physician", "HMIS Billing", "HMIS Administrator", "System Manager")
CASH_ROLES = ("HMIS Front Desk", "HMIS Billing", "Accounts User", "HMIS Administrator", "System Manager")
CLOSE_ROLES = ("HMIS Front Desk", "HMIS Nurse", "Physician", "HMIS Billing", "HMIS Administrator", "System Manager")


def _need(roles, what):
	if frappe.session.user != "Administrator" and not set(frappe.get_roles()) & set(roles):
		frappe.throw(_("You are not allowed to {0}").format(what), frappe.PermissionError)


def _settings():
	return frappe.get_cached_doc("HMIS Settings")


def _as_admin(fn, *a, **kw):
	"""Accounting documents are created as a system step once the caller's role is checked."""
	user = frappe.session.user
	if user == "Administrator":
		return fn(*a, **kw)
	frappe.set_user("Administrator")
	try:
		return fn(*a, **kw)
	finally:
		frappe.set_user(user)


# --------------------------------------------------------------------------- registration


@frappe.whitelist(methods=["POST"])
def register_walk_in(company, practitioner=None, patient=None, patient_data=None, medical_department=None, payer_type="Cash", patient_policy=None,
	service_point=None, collect_fee=0, mode_of_payment=None):
	"""Front desk: a walk-in (existing or new patient) gets a token and an open visit; optionally pay the fee now."""
	_need(DESK_ROLES, _("register patients"))
	from hmis.api.token import issue_token, register_patient

	sp = service_point or frappe.db.get_value("HMIS Service Point", {"company": company, "enabled": 1}, "name")
	dept = medical_department or (frappe.db.get_value("Healthcare Practitioner", practitioner, "department") if practitioner else None)
	if patient:
		open_ = frappe.db.get_value("Patient Visit", {"patient": patient, "company": company, "status": ("in", OPEN), "visit_date": nowdate()})
		if open_:
			frappe.throw(_("{0} already has an open visit today: {1}").format(patient, open_))
	if sp:
		mobile = frappe.db.get_value("Patient", patient, "mobile") if patient else (frappe.parse_json(patient_data or "{}") or {}).get("mobile")
		tok = issue_token(sp, mobile_no=mobile, source="Desk", patient=patient)
		res = register_patient(tok["name"], patient=patient, patient_data=patient_data, practitioner=practitioner, medical_department=dept,
			payer_type=payer_type, patient_policy=patient_policy)
		visit = res["visit"]
	else:  # no service point configured: plain visit, no token
		if not patient:
			p = frappe.get_doc(dict({"doctype": "Patient"}, **frappe.parse_json(patient_data or "{}")))
			p.insert()
			patient = p.name
		need_vitals = cint(_settings().require_vitals_before_consultation)
		v = frappe.get_doc({"doctype": "Patient Visit", "patient": patient, "company": company, "visit_date": nowdate(), "visit_type": "OPD",
			"practitioner": practitioner, "medical_department": dept, "payer_type": payer_type, "patient_policy": patient_policy,
			"status": "Awaiting Vitals" if need_vitals else "Ready for Consultation"})
		v.insert()
		visit = v.name
	set_fee_status(visit)
	out = {"visit": visit, "patient": frappe.db.get_value("Patient Visit", visit, "patient"), "token": frappe.db.get_value("Patient Visit", visit, "queue_token")}
	if cint(collect_fee) and frappe.db.get_value("Patient Visit", visit, "consultation_fee_status") == "To Collect":
		out["invoice"] = bill_consultation(visit, pay=1, mode_of_payment=mode_of_payment)
	return out


# --------------------------------------------------------------------------- consultation fee


def consultation_charge(visit):
	"""(item, rate) of the visit doctor's OPD consultation, or (None, 0)."""
	if not visit.practitioner:
		return None, 0
	p = frappe.db.get_value("Healthcare Practitioner", visit.practitioner, ["op_consulting_charge_item", "op_consulting_charge"], as_dict=True) or {}
	return p.get("op_consulting_charge_item"), flt(p.get("op_consulting_charge"))


def _free_follow_up(visit):
	days = cint(_settings().get("free_follow_up_days"))
	if not days or not visit.practitioner:
		return False
	return bool(frappe.db.exists("Patient Visit", {"patient": visit.patient, "practitioner": visit.practitioner, "name": ("!=", visit.name),
		"consultation_fee_status": ("in", ["Paid", "On Visit Bill"]), "visit_date": (">=", add_days(getdate(visit.visit_date), -days))}))


def visit_on_update(doc, method=None):
	"""Patient Visit on_update: decide the consultation fee once the patient is registered."""
	if doc.status not in ("Booked", "Cancelled") and not doc.consultation_fee_status:
		set_fee_status(doc)


def set_fee_status(visit):
	"""Decide how this visit's consultation fee is handled (set once, at registration)."""
	v = visit if not isinstance(visit, str) else frappe.get_doc("Patient Visit", visit)
	if v.consultation_fee_status:
		return v.consultation_fee_status
	item, rate = consultation_charge(v)
	appointment_paid = v.appointment and cint(frappe.db.get_value("Patient Appointment", v.appointment, "invoiced"))
	if not item or rate <= 0:
		status = None
	elif appointment_paid:
		status = "Paid"
	elif _free_follow_up(v):
		status = "Free Follow-up"
	elif v.payer_type != "Cash" or _settings().get("opd_consultation_billing") == "On the visit bill":
		status = "On Visit Bill"
	else:
		status = "To Collect"
	if status:
		v.consultation_fee_status = status  # keep the in-memory document current for the caller's save
		frappe.db.set_value("Patient Visit", v.name, "consultation_fee_status", status, update_modified=False)
	return status


@frappe.whitelist(methods=["POST"])
def bill_consultation(visit, pay=0, mode_of_payment=None, reference_no=None):
	"""Cash consultation fee at registration: an invoice for the doctor's fee, paid now if pay=1."""
	_need(CASH_ROLES, _("collect consultation fees"))
	v = frappe.get_doc("Patient Visit", visit)
	if v.consultation_invoice:
		frappe.throw(_("The consultation fee is already billed on {0}").format(v.consultation_invoice))
	status = v.consultation_fee_status or set_fee_status(v)
	if status != "To Collect":
		frappe.throw(_("No consultation fee to collect ({0})").format(status or _("no fee set for the doctor")))
	item, rate = consultation_charge(v)
	if not item:
		frappe.throw(_("Set the OP consulting charge item and fee on practitioner {0}").format(v.practitioner))

	def make():
		si = _invoice(v, [(item, 1, rate)], remarks=_("Consultation {0}").format(v.practitioner))
		v.db_set({"consultation_invoice": si, "consultation_fee_status": "Billed"})
		if cint(pay):
			pay_invoice_now(si, mode_of_payment, reference_no=reference_no)
			v.db_set("consultation_fee_status", "Paid")
		return si

	return _as_admin(make)


@frappe.whitelist(methods=["POST"])
def waive_consultation(visit, reason):
	_need(("HMIS Billing", "HMIS Medical Superintendent", "HMIS Administrator", "System Manager"), _("waive consultation fees"))
	if not (reason or "").strip():
		frappe.throw(_("Give the reason for the waiver"))
	v = frappe.get_doc("Patient Visit", visit)
	if v.consultation_invoice:
		frappe.throw(_("Already billed on {0}; use a credit note").format(v.consultation_invoice))
	v.db_set("consultation_fee_status", "Waived")
	v.add_comment("Info", _("Consultation fee waived: {0}").format(reason))


def _invoice(v, rows, remarks=None):
	from hmis.ops.accounting import cost_center_for, income_account_for

	customer = frappe.db.get_value("Patient", v.patient, "customer")
	if not customer:
		from hmis.healthcare.doctype.patient.patient import create_customer

		create_customer(frappe.get_doc("Patient", v.patient))
		customer = frappe.db.get_value("Patient", v.patient, "customer")
	si = frappe.new_doc("Sales Invoice")
	si.update({"customer": customer, "company": v.company, "posting_date": nowdate(), "due_date": nowdate(), "hmis_patient": v.patient, "hmis_visit": v.name,
		"hmis_payer_role": "Patient", "remarks": remarks})
	for f, val in (("patient", v.patient), ("ref_practitioner", v.practitioner)):
		if si.meta.has_field(f):
			si.set(f, val)
	for item, qty, rate in rows:
		si.append("items", {"item_code": item, "qty": qty, "rate": rate})
	si.flags.hmis_payer_checked = True
	si.set_missing_values()
	cc, income = cost_center_for(v.company, v.medical_department), income_account_for(v.company, v.medical_department)
	for row, (_i, _q, rate) in zip(si.items, rows):
		row.rate = rate
		if cc:
			row.cost_center = cc
		if income:
			row.income_account = income
	si.calculate_taxes_and_totals()
	si.insert()
	return si.name


def pay_invoice_now(invoice, mode_of_payment=None, amount=None, reference_no=None):
	"""Submit the invoice if it is a draft, then a Payment Entry for the outstanding (or given) amount."""
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	si = frappe.get_doc("Sales Invoice", invoice)
	if si.docstatus == 0:
		si.submit()
	if flt(si.outstanding_amount) <= 0:
		return None
	pe = get_payment_entry("Sales Invoice", invoice, party_amount=flt(amount) or None)
	mop = mode_of_payment or "Cash"
	if frappe.db.exists("Mode of Payment", mop):
		pe.mode_of_payment = mop
		acc = frappe.db.get_value("Mode of Payment Account", {"parent": mop, "company": si.company}, "default_account")
		if acc:
			pe.paid_to = acc
	pe.reference_no = reference_no or invoice
	pe.reference_date = nowdate()
	pe.insert()
	pe.submit()
	return pe.name


@frappe.whitelist(methods=["POST"])
def collect_payment(invoice, mode_of_payment="Cash", amount=None, reference_no=None):
	"""Cashier: submit and pay a patient invoice of a visit (e.g. the visit bill after consultation)."""
	_need(CASH_ROLES, _("collect payments"))
	si = frappe.db.get_value("Sales Invoice", invoice, ["hmis_visit", "hmis_payer_role", "docstatus"], as_dict=True)
	if not si or not si.hmis_visit:
		frappe.throw(_("{0} is not a visit invoice").format(invoice))
	if si.hmis_payer_role == "Payer":
		frappe.throw(_("{0} is the insurer's share; it is settled by the claim, not at the desk").format(invoice))
	pe = _as_admin(pay_invoice_now, invoice, mode_of_payment, amount, reference_no)
	v = frappe.get_doc("Patient Visit", si.hmis_visit)
	if v.consultation_invoice == invoice:
		v.db_set("consultation_fee_status", "Paid")
	return pe


@frappe.whitelist(methods=["POST"])
def bill_visit(visit):
	"""Visit bill after consultation: orders (and the consultation fee when it was not collected at registration)."""
	_need(CASH_ROLES + ("Physician",), _("bill visits"))
	from hmis.api.billing import make_split_invoices

	return _as_admin(make_split_invoices, visit)


# --------------------------------------------------------------------------- close


@frappe.whitelist(methods=["POST"])
def complete_visit(visit, note=None):
	_need(CLOSE_ROLES, _("close visits"))
	v = frappe.get_doc("Patient Visit", visit)
	if v.status not in ("In Consultation", "Orders Pending"):
		frappe.throw(_("A visit that is {0} cannot be closed; it must have been seen by the doctor").format(v.status))
	if not v.encounter or frappe.db.get_value("Patient Encounter", v.encounter, "docstatus") != 1:
		frappe.throw(_("Submit the doctor's encounter first"))
	unpaid = [x for x in (v.patient_invoice, v.consultation_invoice) if x and flt(frappe.db.get_value("Sales Invoice", x, "outstanding_amount")) > 0
		and frappe.db.get_value("Sales Invoice", x, "docstatus") == 1]
	drafts = [x for x in (v.patient_invoice, v.consultation_invoice) if x and frappe.db.get_value("Sales Invoice", x, "docstatus") == 0]
	_close(v, note)
	warn = []
	if unpaid:
		warn.append(_("unpaid: {0}").format(", ".join(unpaid)))
	if drafts:
		warn.append(_("draft bills: {0}").format(", ".join(drafts)))
	return {"status": "Completed", "warnings": warn}


def _close(v, note=None, user=None):
	v.db_set({"status": "Completed", "completed_on": now_datetime(), "completed_by": user or frappe.session.user})
	if note:
		v.add_comment("Info", note)
	if v.queue_token and frappe.db.exists("HMIS Queue Token", v.queue_token):
		from hmis.api.token import set_token_status

		try:
			set_token_status(v.queue_token, "Completed", silent=True)
		except Exception:
			pass  # token already closed


@frappe.whitelist(methods=["POST"])
def cancel_visit(visit, reason):
	_need(DESK_ROLES, _("cancel visits"))
	if not (reason or "").strip():
		frappe.throw(_("Give the reason"))
	v = frappe.get_doc("Patient Visit", visit)
	if v.status not in ("Booked", "Registered", "Awaiting Vitals", "Ready for Consultation"):
		frappe.throw(_("A visit that is {0} cannot be cancelled; close it instead").format(v.status))
	if v.consultation_invoice and frappe.db.get_value("Sales Invoice", v.consultation_invoice, "docstatus") == 1:
		frappe.throw(_("The consultation fee was paid ({0}); refund it with a credit note first").format(v.consultation_invoice))
	v.db_set("status", "Cancelled")
	v.add_comment("Info", _("Cancelled: {0}").format(reason))


def auto_close_visits():
	"""Daily: OPD visits of earlier days still in Orders Pending become Completed."""
	if not cint(frappe.db.get_single_value("HMIS Settings", "auto_close_opd_visits")):
		return
	for name in frappe.get_all("Patient Visit", filters={"status": "Orders Pending", "visit_date": ("<", nowdate())}, pluck="name"):
		_close(frappe.get_doc("Patient Visit", name), _("Closed automatically at the end of the day"), user="Administrator")


# --------------------------------------------------------------------------- desk


@frappe.whitelist()
def desk(company=None, date=None, practitioner=None, medical_department=None):
	"""Today's OPD visits with what each one is waiting for."""
	_need(DESK_ROLES, _("see the OPD desk"))
	flt_ = {"visit_date": date or nowdate(), "visit_type": ("in", ["OPD", "Follow-up"])}
	for k, val in (("company", company), ("practitioner", practitioner), ("medical_department", medical_department)):
		if val:
			flt_[k] = val
	rows = frappe.get_all("Patient Visit", filters=flt_, fields=["name", "patient", "patient_name", "status", "practitioner", "medical_department", "payer_type",
		"queue_token", "appointment", "news2_score", "news2_risk", "encounter", "patient_invoice", "payer_invoice", "consultation_fee_status",
		"consultation_invoice", "creation", "completed_on"], order_by="creation asc")
	now = now_datetime()
	for r in rows:
		r.token_no = frappe.db.get_value("HMIS Queue Token", r.queue_token, "token_number") if r.queue_token else None
		r.practitioner_name = frappe.db.get_value("Healthcare Practitioner", r.practitioner, "practitioner_name") if r.practitioner else None
		r.waiting_min = round((now - get_datetime(r.creation)).total_seconds() / 60) if r.status in OPEN else None
		r.bill = _bill_state(r.patient_invoice) if r.patient_invoice else None
		r.labs = _lab_state(r.name)
		r.dispense = frappe.db.get_value("HMIS Dispense", {"encounter": r.encounter, "docstatus": ("<", 2)}, "status") if r.encounter else None
	counts = {}
	for r in rows:
		counts[r.status] = counts.get(r.status, 0) + 1
	return {"visits": rows, "counts": counts, "service_point": frappe.db.get_value("HMIS Service Point", {"company": company, "enabled": 1}) if company else None}


def _bill_state(invoice):
	d = frappe.db.get_value("Sales Invoice", invoice, ["docstatus", "outstanding_amount", "grand_total"], as_dict=True)
	if not d:
		return None
	if d.docstatus == 0:
		return f"Draft {d.grand_total:,.0f}"
	return "Paid" if flt(d.outstanding_amount) <= 0 else f"Due {d.outstanding_amount:,.0f}"


def _lab_state(visit):
	reqs = frappe.get_all("HMIS Lab Request", filters={"visit": visit, "status": ("!=", "Cancelled")}, fields=["status", "lab_test"])
	if not reqs:
		return None
	released = sum(1 for r in reqs if r.lab_test and frappe.db.get_value("Lab Test", r.lab_test, "hmis_lab_status") == "Released")
	return f"{released}/{len(reqs)} released"
