"""ER case actions: open, triage, assign, treat, observe, charge, dispose; board, KPIs, mass casualty."""

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate, now_datetime, nowdate

from hmis.engine import er as E

ER_ROLES = ("HMIS Nurse", "Physician", "HMIS Front Desk", "HMIS Administrator", "System Manager")
CLIN = ("HMIS Nurse", "Physician", "HMIS Administrator", "System Manager")
DOCTOR = ("Physician", "HMIS Administrator", "System Manager")


def settings():
	return frappe.get_cached_doc("HMIS ER Settings")


def _need(roles, what):
	if frappe.session.user != "Administrator" and not set(frappe.get_roles()) & set(roles):
		frappe.throw(_("You are not allowed to {0}").format(what), frappe.PermissionError)


def _guard(fn, *a, **kw):
	try:
		return fn(*a, **kw)
	except E.ERRuleError as e:
		frappe.throw(str(e), title=_("ER rule"))


def _case(name):
	return frappe.get_doc("HMIS ER Case", name)


def _move(case, new, **values):
	values["status"] = _guard(E.move, case.status, new)
	case.db_set(values)
	case.reload()


# --------------------------------------------------------------------------- open


def from_registration(doc, method=None):
	"""HMIS Emergency Registration after_insert: open the ER case."""
	if frappe.db.exists("HMIS ER Case", {"registration": doc.name}):
		return
	visit = doc.visit or _visit_for(doc.patient, doc.company)
	case = frappe.get_doc({"doctype": "HMIS ER Case", "patient": doc.patient, "company": doc.company, "registration": doc.name, "visit": visit,
		"arrived_on": now_datetime(), "arrival_mode": doc.arrival_mode or "Walk-in", "medico_legal": cint(doc.medico_legal),
		"police_ob_number": doc.police_ob_number, "chief_complaint": doc.chief_complaint, "mci_batch": frappe.flags.get("hmis_mci_batch"),
		"status": "Waiting Triage"})
	case.insert(ignore_permissions=True)
	if doc.triage_level:  # a level picked at the door (e.g. Red) counts as the first triage
		name = doc.triage_level.split(" - ")[0]
		scale = settings().triage_scale or "SATS"
		if any(lv.name == name for lv in E.SCALES.get(scale, [])):
			_apply_triage(case, E.level(scale, name), None, "set at registration")
	return case.name


def _visit_for(patient, company):
	if not patient:
		return None
	v = frappe.get_doc({"doctype": "Patient Visit", "patient": patient, "company": company, "visit_date": nowdate(), "visit_type": "Emergency",
		"status": "Registered", "payer_type": "Cash", "emergency": 1, "presentation_time": now_datetime()})
	v.flags.ignore_mandatory = True
	v.insert(ignore_permissions=True)
	return v.name


@frappe.whitelist(methods=["POST"])
def open_case(patient, company, arrival_mode="Walk-in", chief_complaint=None, medico_legal=0, police_ob_number=None):
	"""A known patient arrives at the ER."""
	_need(ER_ROLES, _("register ER arrivals"))
	open_ = frappe.db.get_value("HMIS ER Case", {"patient": patient, "status": ("in", E.OPEN)})
	if open_:
		frappe.throw(_("{0} already has an open ER case {1}").format(patient, open_))
	reg = frappe.get_doc({"doctype": "HMIS Emergency Registration", "patient": patient, "sex": frappe.db.get_value("Patient", patient, "sex"),
		"company": company, "arrival_mode": arrival_mode,
		"chief_complaint": chief_complaint, "medico_legal": cint(medico_legal), "police_ob_number": police_ob_number})
	reg.insert(ignore_permissions=True)
	return frappe.db.get_value("HMIS ER Case", {"registration": reg.name})


@frappe.whitelist(methods=["POST"])
def mass_casualty(company, count, batch=None, arrival_mode="Ambulance"):
	"""Register many unidentified casualties at once; each gets a temporary identity and an ER case."""
	_need(ER_ROLES, _("register casualties"))
	batch = batch or "MCI-" + getdate().strftime("%y%m%d")
	start = frappe.db.count("HMIS ER Case", {"mci_batch": batch}) + 1
	ids = _guard(E.mci_ids, batch, cint(count), start)
	cases = []
	sex = next((g for g in ("Other", "Prefer not to say") if frappe.db.exists("Gender", g)), None) or frappe.db.get_value("Gender", {})
	frappe.flags.hmis_mci_batch = batch
	try:
		for i in ids:
			reg = frappe.get_doc({"doctype": "HMIS Emergency Registration", "unknown_patient": 1, "sex": sex, "company": company, "arrival_mode": arrival_mode,
				"identifying_marks": i, "chief_complaint": _("Mass casualty {0}").format(i)})
			reg.insert(ignore_permissions=True)
			cases.append(frappe.db.get_value("HMIS ER Case", {"registration": reg.name}))
	finally:
		frappe.flags.hmis_mci_batch = None
	return {"batch": batch, "cases": cases}


# --------------------------------------------------------------------------- triage


def _apply_triage(case, lv, score, reason):
	case.append("triage_log", {"at": now_datetime(), "level": lv.name, "tews": score, "by_user": frappe.session.user, "reason": reason})
	case.update({"triage_scale": settings().triage_scale or "SATS", "triage_level": lv.name, "triage_rank": lv.rank, "triage_colour": lv.colour,
		"tews": score, "triaged_on": case.triaged_on or now_datetime(), "triaged_by": case.triaged_by or frappe.session.user})
	if case.status == "Waiting Triage":
		case.status = E.move(case.status, "Triaged")
	case.flags.ignore_permissions = True
	case.save()


@frappe.whitelist(methods=["POST"])
def triage(case, mobility=None, rr=None, hr=None, sbp=None, temp=None, avpu=None, trauma=0, spo2=None, chosen=None, discriminator=None,
	reason=None, chief_complaint=None):
	"""Triage or re-triage. SATS computes TEWS from the vitals; another level needs a reason."""
	_need(CLIN, _("triage"))
	c = _case(case)
	if c.status not in E.OPEN:
		frappe.throw(_("The case is closed ({0})").format(c.status))
	f = lambda x: flt(x) if x not in (None, "") else None  # noqa: E731
	c.update({"mobility": mobility or None, "rr": f(rr), "hr": f(hr), "sbp": f(sbp), "temp": f(temp), "avpu": avpu or None, "trauma": cint(trauma),
		"spo2": f(spo2)})
	if chief_complaint:
		c.chief_complaint = chief_complaint
	scale = settings().triage_scale or "SATS"
	vitals = E.Vitals(c.mobility, c.rr, c.hr, c.sbp, c.temp, c.avpu, bool(c.trauma)) if scale == "SATS" else None
	lv, score = _guard(E.triage, scale, vitals, chosen or None, discriminator or None, reason)
	_apply_triage(c, lv, score, reason or ("re-triage" if c.triage_log else None))
	return {"level": lv.name, "tews": score, "colour": lv.colour}


# --------------------------------------------------------------------------- treatment


@frappe.whitelist(methods=["POST"])
def assign(case, bay=None, practitioner=None):
	_need(CLIN, _("assign ER bays and doctors"))
	c = _case(case)
	if bay:
		busy = frappe.db.get_value("HMIS ER Case", {"bay": bay, "status": ("in", E.OPEN), "name": ("!=", c.name)})
		if busy:
			frappe.throw(_("Bay {0} is taken by {1}").format(bay, busy))
	c.db_set({"bay": bay or c.bay, "practitioner": practitioner or c.practitioner})
	return True


def _price(item, rate=None):
	from hmis.ip.billing import _price as p

	return p(item, rate)


def _charge(c, item, qty=1, rate=None, source="Manual", practitioner=None):
	rate = _price(item, rate)
	c.append("charges", {"item_code": item, "qty": flt(qty) or 1, "rate": rate, "amount": (flt(qty) or 1) * rate, "source": source,
		"posted_on": now_datetime(), "practitioner": practitioner})


@frappe.whitelist(methods=["POST"])
def start_treatment(case, practitioner=None):
	"""The doctor sees the patient: the time is recorded and an encounter opens for notes and orders."""
	_need(DOCTOR, _("start treatment"))
	c = _case(case)
	prac = practitioner or c.practitioner or frappe.db.get_value("Healthcare Practitioner", {"user_id": frappe.session.user})
	if not prac:
		frappe.throw(_("Choose the treating doctor"))
	if c.status in ("Waiting Triage", "Triaged", "Observation"):
		c.status = E.move(c.status, "Under Treatment")
	c.practitioner = prac
	c.seen_on = c.seen_on or now_datetime()
	if not c.encounter:
		enc = frappe.get_doc({"doctype": "Patient Encounter", "patient": c.patient, "practitioner": prac, "company": c.company,
			"encounter_date": nowdate(), "encounter_time": now_datetime().strftime("%H:%M:%S")})
		if enc.meta.has_field("hmis_visit"):
			enc.hmis_visit = c.visit
		enc.flags.ignore_mandatory = True
		enc.insert(ignore_permissions=True)
		c.encounter = enc.name
	fee = settings().er_fee_item
	if fee and not any(ch.source == "ER fee" for ch in c.charges):
		_charge(c, fee, source="ER fee", practitioner=prac)
	c.flags.ignore_permissions = True
	c.save()
	return c.encounter


@frappe.whitelist(methods=["POST"])
def add_charge(case, item_code, qty=1, rate=None, source="Manual"):
	_need(CLIN, _("add ER charges"))
	c = _case(case)
	if c.status not in E.OPEN:
		frappe.throw(_("The case is closed ({0})").format(c.status))
	_charge(c, item_code, qty, rate, source)
	c.flags.ignore_permissions = True
	c.save()


@frappe.whitelist(methods=["POST"])
def start_observation(case):
	_need(CLIN, _("start observation"))
	c = _case(case)
	_move(c, "Observation", observation_start=now_datetime(), observation_end=None)


def _close_observation(c):
	if c.observation_start and not c.observation_end:
		end = now_datetime()
		s = settings()
		blocks = E.observation_blocks(get_datetime(c.observation_start), end, flt(s.observation_block_hours) or 6)
		c.observation_end = end
		if s.observation_item:
			_charge(c, s.observation_item, blocks, source=f"Observation x{blocks}")


@frappe.whitelist(methods=["POST"])
def end_observation(case):
	_need(CLIN, _("end observation"))
	c = _case(case)
	_close_observation(c)
	c.status = E.move(c.status, "Under Treatment")
	c.flags.ignore_permissions = True
	c.save()


# --------------------------------------------------------------------------- disposition


@frappe.whitelist(methods=["POST"])
def dispose(case, disposition, note=None, referral_to=None, death_on=None, cause_of_death=None, lama_signed=0, admission_reason=None,
	medical_department=None):
	"""Discharge, admit, refer, LAMA, absconded or died. Charges go to a draft invoice, or to the admission."""
	_need(CLIN if disposition in ("Absconded", "LAMA") else DOCTOR, _("close ER cases"))
	c = _case(case)
	_guard(E.move, c.status, disposition)
	_guard(E.check_disposition, disposition, death_time=death_on, cause=cause_of_death, referral_to=referral_to, lama_signed=bool(cint(lama_signed)),
		has_doctor=bool(c.seen_on))
	_close_observation(c)
	c.update({"status": disposition, "disposition": disposition, "disposition_on": now_datetime(), "disposition_by": frappe.session.user,
		"disposition_note": note, "referral_to": referral_to, "death_on": death_on, "cause_of_death": cause_of_death})
	if disposition == "Admitted":
		_admit(c, admission_reason or c.chief_complaint or _("Admitted from ER"), medical_department)
	elif cint(settings().invoice_on_disposition) and c.charges:
		# the role check above is the gate; the draft invoice is a system step (doctors do not read accounts)
		user = frappe.session.user
		frappe.set_user("Administrator")
		try:
			_invoice(c)
		finally:
			frappe.set_user(user)
	c.flags.ignore_permissions = True
	c.save()
	return {"admission": c.admission, "invoice": c.invoice}


def _admit(c, reason, dept):
	from hmis.ip.admission import request_admission
	from hmis.ip.billing import post_charge

	adm = request_admission(c.patient, reason, company=c.company, visit=c.visit, admission_type="Emergency", admitting_practitioner=c.practitioner,
		medical_department=dept)
	c.admission = adm
	adm_doc = frappe.get_doc("HMIS Admission", adm)
	for ch in c.charges:
		if not ch.moved_to:
			ch.moved_to = post_charge(adm_doc, ch.item_code, ch.qty, ch.rate, source="Manual", gated=False, note=_("From ER case {0}").format(c.name))


def _invoice(c):
	from hmis.healthcare.doctype.patient.patient import create_customer

	customer = frappe.db.get_value("Patient", c.patient, "customer")
	if not customer:
		create_customer(frappe.get_doc("Patient", c.patient))
		customer = frappe.db.get_value("Patient", c.patient, "customer")
	si = frappe.new_doc("Sales Invoice")
	si.update({"customer": customer, "company": c.company, "due_date": nowdate(), "update_stock": 0})
	for f, v in (("patient", c.patient), ("hmis_patient", c.patient), ("hmis_visit", c.visit)):
		if si.meta.has_field(f) and v:
			si.set(f, v)
	for ch in c.charges:
		if not ch.moved_to:
			si.append("items", {"item_code": ch.item_code, "qty": ch.qty, "rate": ch.rate})
	if not si.items:
		return
	si.set_missing_values()
	for row in si.items:
		row.rate = next((ch.rate for ch in c.charges if ch.item_code == row.item_code), row.rate)
	si.insert(ignore_permissions=True)
	c.invoice = si.name
	for ch in c.charges:
		ch.moved_to = ch.moved_to or si.name


# --------------------------------------------------------------------------- board and reports


@frappe.whitelist()
def board(company=None):
	"""Open cases sorted by urgency, with missed targets; bays and their occupancy."""
	_need(ER_ROLES, _("see the ER board"))
	s = settings()
	flt_ = {"status": ("in", E.OPEN)}
	if company:
		flt_["company"] = company
	rows = frappe.get_all("HMIS ER Case", filters=flt_, fields=["name", "patient", "patient_name", "status", "triage_level", "triage_rank", "triage_colour",
		"tews", "arrived_on", "triaged_on", "seen_on", "bay", "practitioner", "chief_complaint", "medico_legal", "mci_batch", "observation_start",
		"encounter"], order_by="arrived_on asc")
	now = now_datetime()
	scale = s.triage_scale or "SATS"
	for r in rows:
		lv = next((x for x in E.SCALES.get(scale, []) if x.name == r.triage_level), None)
		r.alerts = E.overdue(get_datetime(r.arrived_on), get_datetime(r.triaged_on) if r.triaged_on else None, get_datetime(r.seen_on) if r.seen_on else None,
			now, cint(s.door_to_triage_minutes), lv)
		if r.observation_start and E.observation_exceeded(get_datetime(r.observation_start), now, flt(s.observation_max_hours)):
			r.alerts.append(_("in observation over {0} h").format(flt(s.observation_max_hours)))
		r.waiting_min = E.minutes_between(get_datetime(r.arrived_on), now)
	rows.sort(key=lambda r: (0 if not r.triage_rank else 1,  # untriaged first, then by urgency
		 r.triage_rank or 0, str(r.arrived_on)))
	bays = []
	if s.bay_group:
		lft, rgt = frappe.db.get_value("Healthcare Service Unit", s.bay_group, ["lft", "rgt"])
		taken = {r.bay: r.name for r in rows if r.bay}
		for b in frappe.get_all("Healthcare Service Unit", filters={"lft": (">", lft), "rgt": ("<", rgt), "is_group": 0}, pluck="name", order_by="lft"):
			bays.append({"bay": b, "case": taken.get(b)})
	return {"cases": rows, "bays": bays, "scale": scale, "levels": [vars(x) for x in E.SCALES.get(scale, [])]}


@frappe.whitelist()
def kpis(company=None, from_date=None, to_date=None):
	_need(ER_ROLES, _("see ER reports"))
	flt_ = {"arrived_on": ("between", [from_date or nowdate(), (to_date or nowdate()) + " 23:59:59"])}
	if company:
		flt_["company"] = company
	cases = frappe.get_all("HMIS ER Case", filters=flt_, fields=["arrived_on", "triaged_on", "seen_on", "disposition_on", "triage_level", "disposition"])
	g = lambda x: get_datetime(x) if x else None  # noqa: E731
	out = E.kpis([E.CaseTimes(g(c.arrived_on), g(c.triaged_on), g(c.seen_on), g(c.disposition_on), c.triage_level, c.disposition) for c in cases])
	levels = {}
	for c in cases:
		levels[c.triage_level or "Not triaged"] = levels.get(c.triage_level or "Not triaged", 0) + 1
	out["by_level"] = levels
	return out
