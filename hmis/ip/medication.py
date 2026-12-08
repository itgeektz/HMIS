"""Inpatient medication: reconciliation, orders and the medication chart (MAR),
IP indent to pharmacy, returns with automatic balance, ward-stock use and the
T sheet."""

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate, now_datetime, nowdate

from hmis.engine import inpatient as I
from hmis.ip import billing
from hmis.ip.settings import ip, num


def _adm(name):
	return frappe.get_doc("HMIS Admission", name)


def _station(adm):
	if not adm.nursing_station:
		frappe.throw(_("Admission {0} has no nursing station (bed not assigned to a station)").format(adm.name))
	return frappe.get_doc("HMIS Nursing Station", adm.nursing_station)


# ------------------------------------------------------------------ orders and MAR
def order_validate(doc, method=None):
	adm = _adm(doc.admission)
	if adm.status not in ("Admitted", "Discharge Initiated"):
		frappe.throw(_("Medicines can be ordered only for an admitted patient"))
	doc.patient = adm.patient
	doc.high_alert, doc.controlled = frappe.db.get_value("Item", doc.item_code, ["hmis_high_alert", "hmis_controlled"]) or (0, 0)
	doc.end = frappe.utils.add_to_date(get_datetime(doc.start), days=cint(doc.duration_days) or 1)
	if doc.is_new() and not doc.prescriber:
		doc.prescriber = frappe.db.get_value("Healthcare Practitioner", {"user_id": frappe.session.user}, "name")
	if doc.is_new() and not doc.prescriber and not cint(doc.verbal_order):
		frappe.throw(_("Only a doctor prescribes; a nurse must tick Verbal order (the doctor signs it later)"))


def order_after_insert(doc, method=None):
	_make_slots(doc)


def _make_slots(doc, since=None):
	times = None
	if doc.custom_times:
		times = {doc.frequency.upper(): [t.strip() for t in doc.custom_times.split(",") if t.strip()]}
	start = max(get_datetime(doc.start), get_datetime(since)) if since else get_datetime(doc.start)
	try:
		slots = I.mar_slots(doc.frequency, start, get_datetime(doc.end), times)
	except I.RuleStop as e:
		frappe.throw(str(e))
	for t in slots:
		frappe.get_doc({"doctype": "HMIS MAR Entry", "order": doc.name, "admission": doc.admission, "item_code": doc.item_code,
			"scheduled": t, "status": "Due", "dose_given": doc.dose}).insert(ignore_permissions=True)
	return len(slots)


@frappe.whitelist(methods=["POST"])
def change_order(order, action, reason=None):
	"""hold | resume | stop."""
	o = frappe.get_doc("HMIS IP Medication Order", order)
	o.check_permission("write")
	now = now_datetime()
	if action in ("hold", "stop"):
		if not reason:
			frappe.throw(_("Give a reason"))
		frappe.db.sql("""update `tabHMIS MAR Entry` set status='Held', reason=%s where `order`=%s and status='Due' and scheduled>=%s""",
			(f"{action}: {reason}", o.name, now))
		if action == "stop":
			frappe.db.sql("delete from `tabHMIS MAR Entry` where `order`=%s and status='Held' and scheduled>=%s and reason like 'stop:%%'", (o.name, now))
		o.db_set({"status": "Held" if action == "hold" else "Stopped", "stop_reason": reason})
	elif action == "resume":
		frappe.db.sql("""update `tabHMIS MAR Entry` set status='Due', reason=null where `order`=%s and status='Held' and scheduled>=%s and reason like 'hold:%%'""",
			(o.name, now))
		o.db_set("status", "Active")
	return o.status


@frappe.whitelist(methods=["POST"])
def sign_verbal_order(order):
	o = frappe.get_doc("HMIS IP Medication Order", order)
	prac = frappe.db.get_value("Healthcare Practitioner", {"user_id": frappe.session.user}, "name")
	if not prac:
		frappe.throw(_("Only a doctor can sign a verbal order"))
	o.db_set({"prescriber": prac, "verbal_signed_on": now_datetime()})


def unsigned_verbal_orders():
	"""Scheduler: remind about verbal orders past the signing window."""
	hours = num("verbal_order_sign_hours", 12)
	cutoff = frappe.utils.add_to_date(now_datetime(), hours=-hours)
	return frappe.get_all("HMIS IP Medication Order", filters={"verbal_order": 1, "verbal_signed_on": ["is", "not set"], "creation": ["<", cutoff]}, pluck="name")


@frappe.whitelist(methods=["POST"])
def administer(entry, status="Given", scan=None, witness=None, batch_no=None, dose=None, reason=None):
	"""Record a dose. A wristband scan (admission or UHID) is checked against the patient."""
	e = frappe.get_doc("HMIS MAR Entry", entry)
	e.check_permission("write")
	if e.status not in ("Due", "Missed"):
		frappe.throw(_("This dose is already {0}").format(e.status))
	o = frappe.get_doc("HMIS IP Medication Order", e.order)
	adm = _adm(o.admission)
	if scan and str(scan).strip() not in (adm.name, adm.patient):
		frappe.throw(_("Wristband does not match: wrong patient"), title=_("Stop"))
	now = now_datetime()
	if status in ("Given", "Given Late"):
		if I.needs_witness(cint(o.high_alert), cint(o.controlled)):
			if not witness or witness == frappe.session.user:
				frappe.throw(_("{0} is a high-alert or controlled medicine: a second nurse must witness").format(o.item_code))
		late = (now - get_datetime(e.scheduled)).total_seconds() > 3600
		status = "Given Late" if late else "Given"
	elif not reason:
		frappe.throw(_("Give the reason the dose was {0}").format(status.lower()))
	e.db_set({"status": status, "given_by": frappe.session.user, "given_on": now, "witness": witness, "batch_no": batch_no,
		"dose_given": flt(dose) if dose else e.dose_given, "scan_ok": int(bool(scan)), "reason": reason})
	if status.startswith("Given") and ip().bill_on == "Administration":
		billing.post_charge(adm, o.item_code, flt(dose or e.dose_given or 1), None, "Pharmacy", ("HMIS MAR Entry", e.name), gated=False)
	return status


def mark_missed():
	"""Scheduler: doses still Due more than 2 hours after their time become Missed (and show on the worklist)."""
	cutoff = frappe.utils.add_to_date(now_datetime(), hours=-2)
	frappe.db.sql("update `tabHMIS MAR Entry` set status='Missed' where status='Due' and scheduled < %s", cutoff)


@frappe.whitelist()
def medication_chart(admission, date=None):
	day = getdate(date) if date else getdate()
	rows = frappe.db.sql("""select m.name, m.`order`, m.item_code, m.scheduled, m.status, m.given_by, m.given_on, m.witness, m.reason,
		o.dose, o.dose_uom, o.route, o.frequency, o.high_alert, o.controlled
		from `tabHMIS MAR Entry` m join `tabHMIS IP Medication Order` o on o.name = m.`order`
		where m.admission=%s and date(m.scheduled)=%s order by m.scheduled""", (admission, day), as_dict=True)
	return rows


@frappe.whitelist()
def t_sheet(admission, date=None):
	"""Treatment sheet: per medicine, doses due / given / held, issued and balance."""
	day = getdate(date) if date else getdate()
	out = {}
	for r in medication_chart(admission, day):
		x = out.setdefault(r.item_code, {"item_code": r.item_code, "due": 0, "given": 0, "held": 0, "missed": 0, "route": r.route, "frequency": r.frequency})
		x["due"] += 1
		key = "given" if r.status.startswith("Given") else "held" if r.status in ("Held", "Refused") else "missed" if r.status == "Missed" else None
		if key:
			x[key] += 1
	for item, x in out.items():
		x.update(balance_for(admission, item))
	return list(out.values())


# ------------------------------------------------------------------ indent
def indent_validate(doc, method=None):
	if doc.indent_type == "Patient":
		if not doc.admission:
			frappe.throw(_("A patient indent needs the admission"))
		adm = _adm(doc.admission)
		doc.patient = adm.patient
		doc.nursing_station = doc.nursing_station or adm.nursing_station
		doc.company = adm.company
	elif not doc.company:
		doc.company = frappe.db.get_value("HMIS Nursing Station", doc.nursing_station, "company")


def indent_after_insert(doc, method=None):
	"""Patient indents pass the money gate per line; a blocked line waits."""
	if doc.indent_type != "Patient":
		return
	adm = _adm(doc.admission)
	blocked = False
	for it in doc.items:
		res = billing.gate(adm, it.item_code, it.qty_requested)
		it.db_set("gate_state", res.state)
		blocked = blocked or not res.released
	if blocked:
		doc.db_set("status", "Waiting for Money")


@frappe.whitelist(methods=["POST"])
def recheck_indent(indent):
	doc = frappe.get_doc("HMIS IP Indent", indent)
	if doc.status != "Waiting for Money":
		return doc.status
	adm = _adm(doc.admission)
	ok = True
	for it in doc.items:
		res = billing.gate(adm, it.item_code, it.qty_requested)
		it.db_set("gate_state", res.state)
		ok = ok and res.released
	if ok:
		doc.db_set("status", "Requested")
	return doc.status if not ok else "Requested"


@frappe.whitelist(methods=["POST"])
def verify_indent(indent, lines=None):
	"""Pharmacist verifies: lines = [{"idx", "qty_verified", "item_code"(substitute), "note"}]."""
	frappe.only_for(("HMIS Pharmacist", "System Manager"))
	doc = frappe.get_doc("HMIS IP Indent", indent)
	if doc.status != "Requested":
		frappe.throw(_("Indent is {0}").format(doc.status))
	changes = {int(x["idx"]): x for x in (frappe.parse_json(lines) or [])}
	for it in doc.items:
		c = changes.get(it.idx, {})
		if c.get("item_code") and c["item_code"] != it.item_code:
			if not c.get("note"):
				frappe.throw(_("Give the reason for substituting row {0}").format(it.idx))
			it.substitute_for, it.item_code = it.item_code, c["item_code"]
		it.qty_verified = flt(c.get("qty_verified", it.qty_requested))
		it.note = c.get("note") or it.note
	doc.status = "Verified"
	doc.verified_by = frappe.session.user
	doc.flags.ignore_permissions = True
	doc.save()
	return doc.status


@frappe.whitelist(methods=["POST"])
def issue_indent(indent):
	"""Move stock from the IP pharmacy to the station; charge the patient when billing is on dispense."""
	frappe.only_for(("HMIS Pharmacist", "System Manager"))
	doc = frappe.get_doc("HMIS IP Indent", indent)
	if doc.status != "Verified":
		frappe.throw(_("Verify the indent first"))
	st = frappe.get_doc("HMIS Nursing Station", doc.nursing_station)
	if not (st.pharmacy_warehouse and st.warehouse):
		frappe.throw(_("Set the IP pharmacy and ward stock warehouses on {0}").format(st.name))
	se = _transfer(doc.company, st.pharmacy_warehouse, st.warehouse, [(it.item_code, flt(it.qty_verified)) for it in doc.items], doc.name)
	for it in doc.items:
		it.db_set("qty_issued", flt(it.qty_verified))
	doc.db_set({"status": "Issued", "issued_by": frappe.session.user, "stock_entry": se})
	if doc.indent_type == "Patient" and ip().bill_on != "Administration":
		adm = _adm(doc.admission)
		for it in doc.items:
			if flt(it.qty_verified):
				billing.post_charge(adm, it.item_code, flt(it.qty_verified), None, "Pharmacy", ("HMIS IP Indent", doc.name), gated=False)
	return se


def _transfer(company, src, dst, rows, ref, purpose="Material Transfer"):
	se = frappe.new_doc("Stock Entry")
	se.stock_entry_type = purpose
	se.purpose = purpose
	se.company = company
	se.posting_date = nowdate()
	se.set_posting_time = 1
	if se.meta.has_field("remarks"):
		se.remarks = f"HMIS {ref}"
	for item, qty in rows:
		if qty <= 0:
			continue
		r = {"item_code": item, "qty": qty, "uom": frappe.get_cached_value("Item", item, "stock_uom"), "conversion_factor": 1}
		if src:
			r["s_warehouse"] = src
		if dst:
			r["t_warehouse"] = dst
			r["allow_zero_valuation_rate"] = 1
		se.append("items", r)
	if not se.items:
		frappe.throw(_("Nothing to move"))
	se.flags.ignore_permissions = True
	se.insert()
	se.submit()
	return se.name


# ------------------------------------------------------------------ returns
def balance_for(admission, item_code):
	issued = flt(frappe.db.sql("""select coalesce(sum(i.qty_issued),0) from `tabHMIS Indent Item` i join `tabHMIS IP Indent` d on d.name=i.parent
		where d.admission=%s and i.item_code=%s and d.status in ('Issued','Partially Issued')""", (admission, item_code))[0][0])
	issued += flt(frappe.db.sql("select coalesce(sum(qty),0) from `tabHMIS Ward Consumption` where admission=%s and item_code=%s", (admission, item_code))[0][0])
	given = flt(frappe.db.sql("""select coalesce(sum(m.dose_given),0) from `tabHMIS MAR Entry` m where m.admission=%s and m.item_code=%s
		and m.status in ('Given','Given Late')""", (admission, item_code))[0][0])
	returned = flt(frappe.db.sql("""select coalesce(sum(i.qty),0) from `tabHMIS Return Item` i join `tabHMIS IP Return` r on r.name=i.parent
		where r.admission=%s and i.item_code=%s and r.status='Accepted'""", (admission, item_code))[0][0])
	ward_given = flt(frappe.db.sql("select coalesce(sum(qty),0) from `tabHMIS Ward Consumption` where admission=%s and item_code=%s", (admission, item_code))[0][0])
	return {"issued": issued, "given": given + ward_given, "returned": returned, "balance": I.return_balance(issued, given + ward_given, returned)}


@frappe.whitelist()
def return_window(admission):
	"""Every medicine issued to the patient with what can still be returned."""
	items = {r.item_code for r in frappe.db.sql("""select distinct i.item_code from `tabHMIS Indent Item` i join `tabHMIS IP Indent` d on d.name=i.parent
		where d.admission=%s and d.indent_type='Patient' and d.status in ('Issued','Partially Issued')""", admission, as_dict=True)}
	out = []
	for it in sorted(items):
		b = balance_for(admission, it)
		if b["balance"] > 0:
			out.append({"item_code": it, **b})
	return out


def return_validate(doc, method=None):
	adm = _adm(doc.admission)
	doc.patient, doc.nursing_station = adm.patient, adm.nursing_station
	for it in doc.items:
		b = balance_for(doc.admission, it.item_code)["balance"]
		it.balance = b
		if flt(it.qty) > b + 1e-9:
			frappe.throw(_("Row {0}: only {1} of {2} can be returned").format(it.idx, b, it.item_code))


@frappe.whitelist(methods=["POST"])
def accept_return(ret):
	frappe.only_for(("HMIS Pharmacist", "System Manager"))
	doc = frappe.get_doc("HMIS IP Return", ret)
	if doc.status != "Requested":
		frappe.throw(_("Return is {0}").format(doc.status))
	doc.run_method("validate")
	st = frappe.get_doc("HMIS Nursing Station", doc.nursing_station)
	good = [(i.item_code, flt(i.qty)) for i in doc.items if i.condition == "Good"]
	se = _transfer(doc.get("company") or st.company, st.warehouse, st.pharmacy_warehouse, good, doc.name) if good else None
	doc.db_set({"status": "Accepted", "accepted_by": frappe.session.user, "stock_entry": se})
	adm = _adm(doc.admission)
	if ip().bill_on != "Administration":
		for i in doc.items:
			rate = flt(frappe.db.get_value("HMIS IP Charge", {"admission": adm.name, "item_code": i.item_code, "source": "Pharmacy", "status": "Active"}, "rate"))
			billing.post_charge(adm, i.item_code, -flt(i.qty), rate or None, "Return", ("HMIS IP Return", doc.name), gated=False)
	return se


# ------------------------------------------------------------------ ward stock
def consumption_validate(doc, method=None):
	adm = _adm(doc.admission)
	if adm.status not in ("Admitted", "Discharge Initiated"):
		frappe.throw(_("Patient is not admitted"))
	hi, ctrl = frappe.db.get_value("Item", doc.item_code, ["hmis_high_alert", "hmis_controlled"]) or (0, 0)
	if cint(ctrl) and (not doc.witness or doc.witness == frappe.session.user):
		frappe.throw(_("{0} is a controlled drug: a second signature (witness) is required").format(doc.item_code))


def consumption_after_insert(doc, method=None):
	adm = _adm(doc.admission)
	st = frappe.get_doc("HMIS Nursing Station", doc.nursing_station)
	if not st.warehouse:
		frappe.throw(_("{0} has no ward stock warehouse").format(st.name))
	if not cint(doc.emergency):
		billing.check_or_throw(adm, doc.item_code, doc.qty)
	se = _transfer(st.company, st.warehouse, None, [(doc.item_code, flt(doc.qty))], doc.name, "Material Issue")
	charge = billing.post_charge(adm, doc.item_code, flt(doc.qty), None, "Ward Stock", ("HMIS Ward Consumption", doc.name), gated=False)
	doc.db_set({"stock_entry": se, "charge": charge})
