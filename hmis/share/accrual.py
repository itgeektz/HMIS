"""Share lines: built from OP invoices and IP bills, kept current as money
arrives, held / released, and reversed on cancellation."""

from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, now_datetime, nowdate

from hmis.engine import doctor_share as S
from hmis.share import policy as P

KIND_BY_SOURCE = {"Lab Test": "Lab", "Radiology Examination": "Radiology", "Clinical Procedure": "Procedure", "Patient Encounter": "Consultation",
	"HMIS Clinical Note": "Ward Round", "HMIS Bedside Test": "Lab"}


# ------------------------------------------------------------------ rules
def rules_for(company):
	out = []
	for r in frappe.get_all("HMIS Share Rule", filters={"company": company, "enabled": 1},
		fields=["name", "role", "applies_to_type", "applies_to", "payer_type", "practitioner", "medical_department", "value_type", "value",
			"base", "eligible_pct", "trigger", "priority", "valid_from", "valid_till"]):
		splits = [S.Split(s.sub_role, s.kind, flt(s.value), bool(cint(s.lead))) for s in frappe.get_all("HMIS Share Split",
			filters={"parent": r.name, "parenttype": "HMIS Share Rule"}, fields=["sub_role", "kind", "value", "lead"], order_by="idx")]
		out.append(S.Rule(r.name, r.role, r.applies_to_type, r.applies_to or "", r.payer_type or "Any", r.practitioner, r.medical_department,
			r.value_type, flt(r.value), r.base or "Item", flt(r.eligible_pct) if r.eligible_pct not in (None, "") else 100, splits, r.trigger or None,
			cint(r.priority), getdate(r.valid_from) if r.valid_from else None, getdate(r.valid_till) if r.valid_till else None))
	return out


# ------------------------------------------------------------------ doctors and evidence
def _engagement(practitioner, company):
	c = P.contract_for(practitioner, company)
	return (c.engagement_type, c.supervisor) if c else ("Visiting", None)


def _doctor(practitioner, company, sub_role=None):
	eng, sup = _engagement(practitioner, company)
	return S.Doctor(practitioner, sub_role, eng, sup)


def doctors_from_source(dt, dn, company):
	"""Doctors and evidence from the clinical record behind a bill line."""
	docs, evidence, ok = {}, (None, None), True
	if not (dt and dn) or not frappe.db.exists(dt, dn):
		return docs, evidence, ok
	d = frappe.get_doc(dt, dn)
	if dt == "Clinical Procedure":
		team = d.get("hmis_team") or []
		if team:
			docs[S.PERFORMING] = [_doctor(t.practitioner, company, t.sub_role) for t in team]
			ok = cint(d.get("hmis_op_note_signed")) or all(cint(t.signed) for t in team)
		elif d.get("practitioner"):
			docs[S.PERFORMING] = [_doctor(d.practitioner, company)]
			ok = bool(cint(d.get("hmis_op_note_signed")) or d.get("status") == "Completed")
		evidence = (dt, dn)
	elif dt in ("Lab Test", "Radiology Examination"):
		if d.get("practitioner"):
			docs[S.ORDERING] = [_doctor(d.practitioner, company)]
		auth = d.get("hmis_authorising_practitioner")
		if auth:
			docs[S.AUTHORISING] = [_doctor(auth, company)]
		ok = d.docstatus == 1
		evidence = (dt, dn)
	elif dt == "Patient Encounter":
		docs[S.PERFORMING] = [_doctor(d.practitioner, company)]
		ok = d.docstatus == 1
		evidence = (dt, dn)
	elif dt == "HMIS Clinical Note":
		if d.practitioner:
			docs[S.ATTENDING] = [_doctor(d.practitioner, company)]
		ok = bool(cint(d.signed))
		evidence = (dt, dn)
	return docs, evidence, ok


# ------------------------------------------------------------------ payer type
def payer_type_of_invoice(si):
	if si.get("hmis_payer_role") == "Patient":
		return "Cash"
	try:
		sha_customer = frappe.db.get_single_value("DHA Settings", "sha_customer")
	except Exception:
		sha_customer = None
	if sha_customer and si.customer == sha_customer:
		return "SHA"
	plan = si.get("hmis_payer_plan")
	if plan:
		kind = (frappe.db.get_value("HMIS Payer Plan", plan, "payer_kind") or "").upper()
		return {"SHA": "SHA", "CORPORATE": "Corporate", "CASH": "Cash"}.get(kind, "Insurer")
	return "Insurer" if si.get("hmis_payer_role") == "Payer" else "Cash"


def payer_type_of_key(key):
	k = (key or "cash").split(":")[0].lower()
	return {"sha": "SHA", "insurer": "Insurer", "insurance": "Insurer", "corporate": "Corporate"}.get(k, "Cash")


# ------------------------------------------------------------------ build bill lines
def lines_from_invoice(si):
	v = frappe.get_doc("Patient Visit", si.hmis_visit) if si.get("hmis_visit") and frappe.db.exists("Patient Visit", si.hmis_visit) else None
	payer_type = payer_type_of_invoice(si)
	dept = v.medical_department if v else None
	out = []
	for row in si.items:
		kind = row.get("hmis_order_kind") or KIND_BY_SOURCE.get(row.get("reference_dt"))
		docs, evidence, ok = doctors_from_source(row.get("reference_dt"), row.get("reference_dn"), si.company)
		if row.get("hmis_performing_practitioner"):
			docs[S.PERFORMING] = [_doctor(row.hmis_performing_practitioner, si.company)]
		if row.get("hmis_ordering_practitioner"):
			docs[S.ORDERING] = [_doctor(row.hmis_ordering_practitioner, si.company)]
		if row.get("hmis_authorising_practitioner"):
			docs[S.AUTHORISING] = [_doctor(row.hmis_authorising_practitioner, si.company)]
		if v and v.practitioner:
			if not docs.get(S.PERFORMING) and (not kind or kind == "Consultation"):
				docs[S.PERFORMING] = [_doctor(v.practitioner, si.company)]
			if kind in ("Lab", "Radiology", "Medication") and not docs.get(S.ORDERING):
				docs[S.ORDERING] = [_doctor(v.practitioner, si.company)]
		if v and v.get("hmis_referred_by"):
			docs[S.REFERRING] = [_doctor(v.hmis_referred_by, si.company)]
		list_amount = flt(row.price_list_rate or row.rate) * flt(row.qty)
		net = flt(row.net_amount if row.get("net_amount") not in (None, 0) else row.amount)
		disc = max(0.0, list_amount - net)
		marked = bool(cint(row.get("hmis_discount_adjusts_doctor_share")) or cint(si.get("hmis_discount_adjusts_doctor_share")))
		out.append((S.BillLine(row.name, row.item_code, flt(row.qty), net, payer_type, si.customer, row.item_group, kind,
			None, dept, docs, disc, marked, ok, v.get("hmis_referral_source") if v else None, si.name, getdate(si.posting_date)), evidence))
	return out


def lines_from_admission(adm):
	out = []
	referred = adm.get("referred_by")
	for c in frappe.get_all("HMIS IP Charge", filters={"admission": adm.name, "status": "Active"}, fields=["*"]):
		if c.source in ("Room", "Auto", "Return"):
			continue
		docs, evidence, ok = doctors_from_source(c.reference_doctype, c.reference_name, adm.company)
		if c.evidence_doctype:
			d2, ev2, ok = doctors_from_source(c.evidence_doctype, c.evidence_name, adm.company)
			evidence = ev2
			for k, v in d2.items():
				docs.setdefault(k, v)
		for role, field in ((S.PERFORMING, "performing_practitioner"), (S.ORDERING, "ordering_practitioner"), (S.AUTHORISING, "authorising_practitioner")):
			if c.get(field):
				docs[role] = [_doctor(c.get(field), adm.company)]
		kind = c.order_kind or KIND_BY_SOURCE.get(c.reference_doctype) or {"Pharmacy": "Medication", "Ward Stock": "Medication", "Bedside Test": "Lab"}.get(c.source)
		if kind == "Ward Round" and S.PERFORMING in docs and S.ATTENDING not in docs:
			docs[S.ATTENDING] = docs.pop(S.PERFORMING)
		if referred:
			docs[S.REFERRING] = [_doctor(referred, adm.company)]
		pkg = None
		portions = [(c.payer_key, payer_type_of_key(c.payer_key), flt(c.payer_share)), ("cash", "Cash", flt(c.cash_share))]
		if not any(a for _k, _t, a in portions):
			# bundled / zero-priced service (e.g. ward round inside a per diem): fixed-rate shares still apply
			portions = [(c.payer_key or "cash", payer_type_of_key(c.payer_key), 0.0)]
		for key, ptype, amt in portions:
			if not amt and len(portions) > 1:
				continue
			out.append((S.BillLine(f"{c.name}:{ptype}", c.item_code, flt(c.qty), amt, ptype, key, frappe.get_cached_value("Item", c.item_code, "item_group"),
				kind, pkg, adm.medical_department, docs, flt(c.discount_amount) if ptype == "Cash" else 0, bool(cint(c.get("discount_adjusts_doctor_share"))),
				ok, adm.get("referral_source"),
				adm.name, getdate(c.service_date) if c.service_date else getdate()), evidence))
	return out


# ------------------------------------------------------------------ create share lines
def _collected_fraction(source_doctype, source_name, payer_type):
	if source_doctype == "Sales Invoice":
		gt, out = frappe.db.get_value("Sales Invoice", source_name, ["grand_total", "outstanding_amount"]) or (0, 0)
		return Decimal(1) if not flt(gt) else max(Decimal(0), min(Decimal(1), Decimal(str((flt(gt) - flt(out)) / flt(gt)))))
	if source_doctype == "HMIS Admission" and payer_type == "Cash":
		from hmis.ip import billing

		cash = billing.cash_billed(source_name)
		dep = billing.deposits_total(source_name)
		return Decimal(1) if cash <= 0 else max(Decimal(0), min(Decimal(1), Decimal(str(dep / cash))))
	return Decimal(0)  # payer money is recorded through record_payer_outcome


def accrue(source_doctype, source_name, built, company, patient=None, posting_date=None):
	"""Create share lines for a finalised bill (idempotent per source)."""
	if frappe.db.exists("HMIS Share Line", {"source_doctype": source_doctype, "source_name": source_name, "is_adjustment": 0, "state": ["!=", "Reversed"]}):
		return []
	rules = rules_for(company)
	if not rules and not frappe.db.exists("HMIS Share Policy", {"enabled": 1}):
		return []
	made = []
	by_doctor_policy = {}
	for line, evidence in built:
		docs = {d.practitioner for ds in line.doctors.values() for d in ds}
		if not docs:
			continue
		first = next(iter(docs))
		pol, _prov, contract = by_doctor_policy.get(first) or P.resolve(company, first, posting_date)
		by_doctor_policy[first] = (pol, _prov, contract)
		for calc in S.compute([line], rules, pol, getdate(posting_date)):
			pol2, _p2, con2 = P.resolve(company, calc.practitioner, posting_date)
			ev_ok = calc.evidence_ok or not cint(pol2.get("evidence_required"))
			frac = _collected_fraction(source_doctype, source_name, calc.payer_type)
			collected = S.m(Decimal(str(line.amount)) * frac)
			real = S.realised(calc.trigger, calc.gross, Decimal(str(line.amount)), collected) if ev_ok else S.m(0)
			doc = frappe.get_doc({
				"doctype": "HMIS Share Line", "practitioner": calc.practitioner, "role": calc.role, "sub_role": calc.sub_role, "company": company,
				"posting_date": posting_date or nowdate(), "patient": patient, "payer_type": calc.payer_type, "payer_key": calc.payer_key,
				"item_code": line.item_code, "package": line.package, "source_doctype": source_doctype, "source_name": source_name, "source_line": line.key,
				"billed_amount": float(line.amount), "eligible_amount": float(calc.eligible), "rate_type": calc.rate_type, "rate": calc.rate,
				"gross_share": float(calc.gross), "trigger": calc.trigger, "collected_amount": float(collected), "realised_amount": float(real),
				"evidence_doctype": evidence[0], "evidence_name": evidence[1], "evidence_ok": int(bool(ev_ok)),
				"state": S.state_for(calc.trigger, real, calc.gross, ev_ok, False), "rule": calc.rule, "contract": con2.name if con2 else None,
				"policy_snapshot": P.snapshot(pol2), "note": calc.note,
			})
			doc.insert(ignore_permissions=True)
			made.append(doc.name)
	return made


def accrue_invoice(si, method=None):
	"""Sales Invoice on_submit."""
	if not frappe.db.exists("DocType", "HMIS Share Line"):
		return
	if cint(si.get("is_return")):
		return reverse_invoice(frappe.get_doc("Sales Invoice", si.return_against), credit_note=si) if si.get("return_against") else None
	if not si.get("hmis_visit") and not any(r.get("hmis_performing_practitioner") for r in si.items):
		return
	return accrue("Sales Invoice", si.name, lines_from_invoice(si), si.company, si.get("hmis_patient") or si.get("patient"), si.posting_date)


def accrue_admission(adm):
	"""Inpatient: share lines when the bill is locked."""
	return accrue("HMIS Admission", adm.name, lines_from_admission(adm), adm.company, adm.patient, nowdate())


# ------------------------------------------------------------------ reversals
def _negative(line, amount, reason, review=None, reason_code=None, state="Payable"):
	d = frappe.get_doc({
		"doctype": "HMIS Share Line", "practitioner": line.practitioner, "role": line.role, "sub_role": line.sub_role, "company": line.company,
		"posting_date": nowdate(), "patient": line.patient, "payer_type": line.payer_type, "payer_key": line.payer_key, "item_code": line.item_code,
		"source_doctype": line.source_doctype, "source_name": line.source_name, "source_line": line.source_line, "gross_share": float(amount),
		"realised_amount": float(amount), "trigger": line.trigger, "state": state, "is_adjustment": 1, "adjusts": line.name, "review": review,
		"reason_code": reason_code, "note": reason, "evidence_ok": 1, "contract": line.contract,
	})
	d.insert(ignore_permissions=True)
	return d.name


def reverse_source(source_doctype, source_name, reason):
	"""Bill cancelled or refunded: unpaid lines are reversed; paid ones get a recovery on the next payout."""
	out = []
	for ln in frappe.get_all("HMIS Share Line", filters={"source_doctype": source_doctype, "source_name": source_name, "is_adjustment": 0,
		"state": ["!=", "Reversed"]}, fields=["*"]):
		if flt(ln.paid_amount):
			out.append(_negative(frappe._dict(ln), -flt(ln.paid_amount), reason))
			frappe.db.set_value("HMIS Share Line", ln.name, {"state": "Adjusted", "note": reason})
		else:
			frappe.db.set_value("HMIS Share Line", ln.name, {"state": "Reversed", "realised_amount": 0, "note": reason})
	return out


def reverse_invoice(si, method=None, credit_note=None):
	reason = _("Credit note {0}").format(credit_note.name) if credit_note else _("Invoice {0} cancelled").format(si.name)
	return reverse_source("Sales Invoice", si.name, reason)


# ------------------------------------------------------------------ realisation, evidence, holds
def refresh(company=None):
	"""Scheduler: realise collection-basis lines as money arrives; re-check evidence."""
	f = {"state": ["in", ["Accrued", "Payable"]], "is_adjustment": 0}
	if company:
		f["company"] = company
	n = 0
	for ln in frappe.get_all("HMIS Share Line", filters=f, fields=["name", "state", "source_doctype", "source_name", "payer_type", "trigger", "gross_share",
		"billed_amount", "collected_amount", "realised_amount", "paid_amount", "evidence_ok", "evidence_doctype", "evidence_name", "policy_snapshot"]):
		ev = bool(ln.evidence_ok)
		if not ev and ln.evidence_doctype:
			_docs, _e, ev = doctors_from_source(ln.evidence_doctype, ln.evidence_name, company)
			ev = bool(ev)
		collected = Decimal(str(ln.collected_amount or 0))
		if ln.source_doctype == "Sales Invoice" or (ln.source_doctype == "HMIS Admission" and ln.payer_type == "Cash"):
			collected = S.m(Decimal(str(ln.billed_amount or 0)) * _collected_fraction(ln.source_doctype, ln.source_name, ln.payer_type))
		real = S.realised(ln.trigger, Decimal(str(ln.gross_share)), Decimal(str(ln.billed_amount or 0)), collected) if ev else S.m(0)
		state = S.state_for(ln.trigger, real, Decimal(str(ln.gross_share)), ev, False, Decimal(str(ln.paid_amount or 0)))
		if (float(real), state, int(ev), float(collected)) != (flt(ln.realised_amount), ln.state, cint(ln.evidence_ok), flt(ln.collected_amount)):
			frappe.db.set_value("HMIS Share Line", ln.name, {"realised_amount": float(real), "state": state, "evidence_ok": int(ev), "collected_amount": float(collected)},
				update_modified=False)
			n += 1
	return n


def _check_hold_right(company):
	if not (set(frappe.get_roles()) & P.hold_roles(company)):
		frappe.throw(_("Only {0} can hold or release doctor share").format(", ".join(sorted(P.hold_roles(company)))), frappe.PermissionError)


@frappe.whitelist(methods=["POST"])
def hold(lines=None, practitioner=None, company=None, reason=None):
	if not reason:
		frappe.throw(_("Give a reason for the hold"))
	names = frappe.parse_json(lines) if lines else frappe.get_all("HMIS Share Line", filters={"practitioner": practitioner, "company": company,
		"state": ["in", ["Accrued", "Payable"]]}, pluck="name")
	if not lines:
		reason = f"DOCTOR: {reason}"
	for n in names:
		ln = frappe.get_doc("HMIS Share Line", n)
		_check_hold_right(ln.company)
		if ln.state in ("Paid", "Reversed"):
			continue
		ln.db_set({"state": "Held", "hold_reason": reason, "held_by": frappe.session.user})
	return len(names)


@frappe.whitelist(methods=["POST"])
def release(lines=None, practitioner=None, company=None, note=None):
	names = frappe.parse_json(lines) if lines else frappe.get_all("HMIS Share Line", filters={"practitioner": practitioner, "company": company, "state": "Held"}, pluck="name")
	for n in names:
		ln = frappe.get_doc("HMIS Share Line", n)
		_check_hold_right(ln.company)
		if ln.state != "Held":
			continue
		state = S.state_for(ln.trigger, Decimal(str(ln.realised_amount or 0)), Decimal(str(ln.gross_share)), bool(ln.evidence_ok), False, Decimal(str(ln.paid_amount or 0)))
		if ln.is_adjustment:
			state = "Payable"
		ln.db_set({"state": state, "released_by": frappe.session.user, "released_on": now_datetime(), "note": ((ln.note or "") + f"\nReleased: {note or ''}").strip()})
	return len(names)
