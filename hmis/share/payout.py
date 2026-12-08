"""Payout run: payable lines − recoveries (capped) − collection fee − tax −
retention = net, per doctor; posted to HRMS payroll (employees) or a Purchase
Invoice (visiting doctors), with a statement per doctor."""

import json
from decimal import Decimal

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate, nowdate

from hmis.engine import doctor_share as S
from hmis.share import accrual, policy as P
from hmis.utils.context import settings


def _doctor_inputs(company, practitioner, to_date):
	pos = frappe.get_all("HMIS Share Line", filters={"company": company, "practitioner": practitioner, "state": "Payable", "posting_date": ["<=", to_date],
		"gross_share": [">", 0], "role": ["!=", "Retention"]}, fields=["name", "payer_type", "realised_amount", "paid_amount", "trigger", "collected_amount",
		"billed_amount", "patient", "item_code", "source_name", "role", "sub_role", "is_adjustment", "note"])
	neg = frappe.get_all("HMIS Share Line", filters={"company": company, "practitioner": practitioner, "state": "Payable", "gross_share": ["<", 0]},
		fields=["name", "realised_amount", "paid_amount", "posting_date", "review", "reason_code", "note", "source_name", "item_code", "patient"])
	ret = frappe.get_all("HMIS Share Line", filters={"company": company, "practitioner": practitioner, "role": "Retention", "state": "Held"},
		fields=["name", "gross_share", "posting_date"])
	lines = []
	for p in pos:
		amt = S.m(Decimal(str(p.realised_amount or 0)) - Decimal(str(p.paid_amount or 0)))
		if amt > 0:
			unreal = p.payer_type != "Cash" and p.trigger in (S.BILLING, S.CLAWBACK) and flt(p.collected_amount) < flt(p.billed_amount)
			lines.append((p, S.PayLine(p.name, p.payer_type, amt, unreal)))
	recs = []
	for n in neg:
		left = S.m(-Decimal(str(n.realised_amount or 0)) - Decimal(str(n.paid_amount or 0)))
		if left > 0:
			recs.append((n, S.Recovery(n.name, left, getdate(n.posting_date), True)))
	held = [S.RetentionHeld(r.name, S.m(r.gross_share), getdate(r.posting_date)) for r in ret]
	return lines, recs, held


@frappe.whitelist(methods=["POST"])
def prepare(company, period_to=None):
	"""Draft payout for every doctor with payable share (held doctors flagged, not paid)."""
	frappe.only_for(("HMIS Share Approver", "System Manager"))
	accrual.refresh(company)
	from hmis.share import outcomes

	outcomes.apply_due()
	period_to = period_to or nowdate()
	pracs = {r.practitioner for r in frappe.get_all("HMIS Share Line", filters={"company": company, "state": ["in", ["Payable", "Held"]]}, fields=["practitioner"])}
	po = frappe.get_doc({"doctype": "HMIS Share Payout", "company": company, "period_to": period_to, "status": "Draft", "prepared_by": frappe.session.user})
	for prac in sorted(pracs):
		pol, _prov, contract = P.resolve(company, prac, period_to)
		lines, recs, held = _doctor_inputs(company, prac, period_to)
		if not lines and not recs and not held:
			continue
		trule = P.tax_rule(pol.get("tax_rule"), period_to)
		before_taxable = before_tax = 0
		lower = None
		if trule:
			ps, pe = S.period_bounds(getdate(period_to), trule.threshold_period, trule.fy_start_month)
			prior = frappe.db.sql("""select coalesce(sum(d.taxable),0), coalesce(sum(d.tax),0) from `tabHMIS Share Payout Doctor` d
				join `tabHMIS Share Payout` p on p.name=d.parent where p.status='Posted' and p.company=%s and d.practitioner=%s
				and p.period_to between %s and %s and d.held=0""", (company, prac, ps, pe))[0]
			before_taxable, before_tax = flt(prior[0]), flt(prior[1])
			if contract and contract.lower_deduction_pct not in (None, "") and flt(contract.lower_deduction_pct) >= 0 and contract.get("lower_deduction_valid_till") \
				and getdate(contract.lower_deduction_valid_till) >= getdate(period_to):
				lower = flt(contract.lower_deduction_pct)
		hold_all = bool(frappe.db.exists("HMIS Share Line", {"company": company, "practitioner": prac, "state": "Held", "role": ["!=", "Retention"], "hold_reason": ["like", "DOCTOR:%"]}))
		st = S.payout([x for _p, x in lines], [x for _n, x in recs], pol, today=getdate(period_to),
			resident=(contract.tax_residency if contract else "Resident") == "Resident",
			employee=(contract.engagement_type if contract else "") == "Employee",
			on_notice=(contract.status if contract else "") == "On Notice", retention_held=held,
			exited=(contract.status if contract else "") == "Exited", tax_rule=trule, has_pin=bool(contract and contract.tax_pin) or not trule or not trule.no_pin_pct,
			period_taxable_before=before_taxable, period_tax_before=before_tax, lower_rate=lower)
		tax_info = {}
		if trule:
			ps, pe = S.period_bounds(getdate(period_to), trule.threshold_period, trule.fy_start_month)
			tax_info = {"tax_rule": trule.name, "tax_rate": float(getattr(st, "tax_rate", 0) or 0), "taxable": float(st.taxable),
				"tax_period_start": ps, "tax_period_end": pe, "tax_due_date": S.remittance_due(getdate(period_to), trule),
				"tax_note": getattr(st, "tax_note", "")[:140]}
		detail = {
			"lines": [{"line": p.name, "patient": p.patient, "service": p.item_code, "bill": p.source_name, "payer": p.payer_type, "role": p.role,
				"sub_role": p.sub_role, "amount": float(x.amount), "status": "paid before payer paid" if x.unrealised else "paid", "note": p.note} for p, x in lines],
			"recoveries": [{"line": n.name, "bill": n.source_name, "service": n.item_code, "reason": n.reason_code or n.note, "review": n.review,
				"applied": float(dict(st.recoveries_applied).get(n.name, 0)), "carried": float(dict(st.recoveries_carried).get(n.name, 0))} for n, _r in recs],
			"retention_released": [{"line": a, "amount": float(b)} for a, b in st.retention_released],
			"expired_recoveries": st.expired_recoveries,
			"policy": {k: pol.get(k) for k in ("collection_fee_on", "collection_fee_pct", "tax_type", "tax_resident_pct", "clawback_cap_pct", "retention_pct")},
		}
		po.append("doctors", {"practitioner": prac, "gross": float(st.gross), "recoveries": float(sum(a for _n, a in st.recoveries_applied)),
			"collection_fee": float(st.collection_fee), "tax": float(st.tax), "retention": float(st.retention),
			"retention_released": float(sum(a for _n, a in st.retention_released)), "net": float(st.net), "unrealised": float(st.unrealised),
			"carried_forward": float(sum(a for _n, a in st.recoveries_carried)), "held": int(hold_all), "statement": json.dumps(detail, default=str),
			"taxable": float(st.taxable), **tax_info})
	po.total_gross = sum(flt(d.gross) for d in po.doctors if not d.held)
	po.total_net = sum(flt(d.net) for d in po.doctors if not d.held)
	po.total_tax = sum(flt(d.tax) for d in po.doctors if not d.held)
	po.insert(ignore_permissions=True)
	return po.name


@frappe.whitelist(methods=["POST"])
def approve(payout):
	frappe.only_for(("HMIS Share Approver", "System Manager"))
	po = frappe.get_doc("HMIS Share Payout", payout)
	if po.status != "Draft":
		frappe.throw(_("Payout is {0}").format(po.status))
	if po.prepared_by == frappe.session.user and frappe.session.user != "Administrator":
		frappe.throw(_("The person who prepared the payout cannot approve it"))
	po.db_set({"status": "Approved", "approved_by": frappe.session.user})
	return "Approved"


@frappe.whitelist(methods=["POST"])
def post(payout):
	"""Create payroll / supplier documents and mark lines paid."""
	frappe.only_for(("HMIS Share Approver", "System Manager"))
	po = frappe.get_doc("HMIS Share Payout", payout)
	if po.status != "Approved":
		frappe.throw(_("Approve the payout first"))
	s = settings()
	currency = frappe.get_cached_value("Company", po.company, "default_currency")
	fac = P.facility_policy_doc(po.company)
	for d in po.doctors:
		if cint(d.held):
			continue
		det = json.loads(d.statement or "{}")
		employee, supplier = frappe.db.get_value("Healthcare Practitioner", d.practitioner, ["employee", "supplier"]) or (None, None)
		pre_tax = flt(d.net) + flt(d.tax)
		out_dt = out_name = None
		if flt(d.net) > 0 and employee:
			if not s.get("fee_salary_component"):
				frappe.throw(_("Set Fee Salary Component in HMIS Settings"))
			ads = frappe.get_doc({"doctype": "Additional Salary", "employee": employee, "company": po.company, "currency": currency,
				"salary_component": s.fee_salary_component, "amount": pre_tax, "payroll_date": po.period_to, "overwrite_salary_structure_amount": 0})
			ads.insert(ignore_permissions=True)
			ads.submit()
			out_dt, out_name = "Additional Salary", ads.name
		elif flt(d.net) > 0 and supplier:
			if not s.get("fee_payout_item"):
				frappe.throw(_("Set Fee Payout Item in HMIS Settings"))
			pi = frappe.get_doc({"doctype": "Purchase Invoice", "supplier": supplier, "company": po.company, "posting_date": nowdate(),
				"bill_no": f"{po.name}-{d.practitioner}"[:140],
				"items": [{"item_code": s.fee_payout_item, "qty": 1, "rate": pre_tax, "description": _("Doctor share {0} (after recoveries, collection fee and retention)").format(po.name)}]})
			tax_account = (d.tax_rule and frappe.db.get_value("HMIS Share Tax Rule", d.tax_rule, "liability_account")) or (fac and fac.wht_account)
			if flt(d.tax) and tax_account:
				pi.append("taxes", {"charge_type": "Actual", "account_head": tax_account, "description": _("Withholding tax"), "tax_amount": flt(d.tax),
					"add_deduct_tax": "Deduct", "category": "Total"})
			pi.set_missing_values()
			pi.insert(ignore_permissions=True)
			out_dt, out_name = "Purchase Invoice", pi.name
		elif flt(d.net) > 0:
			frappe.throw(_("{0} has neither an Employee nor a Supplier linked").format(d.practitioner))
		for ln in det.get("lines", []):
			cur = frappe.db.get_value("HMIS Share Line", ln["line"], ["paid_amount", "realised_amount", "gross_share"], as_dict=True)
			paid = flt(cur.paid_amount) + flt(ln["amount"])
			frappe.db.set_value("HMIS Share Line", ln["line"], {"paid_amount": paid, "payout": po.name, "paid_unrealised": int(ln["status"] != "paid"),
				"state": "Paid" if paid >= flt(cur.gross_share) - 0.005 else "Payable"})
		for r in det.get("recoveries", []):
			if r["applied"]:
				cur = frappe.db.get_value("HMIS Share Line", r["line"], ["paid_amount", "realised_amount"], as_dict=True)
				done = flt(cur.paid_amount) + r["applied"]
				frappe.db.set_value("HMIS Share Line", r["line"], {"paid_amount": done, "payout": po.name,
					"state": "Paid" if done >= -flt(cur.realised_amount) - 0.005 else "Payable"})
		for name in det.get("expired_recoveries", []):
			frappe.db.set_value("HMIS Share Line", name, {"state": "Reversed", "note": _("Recovery older than the agreed limit: not recovered")})
		for r in det.get("retention_released", []):
			frappe.db.set_value("HMIS Share Line", r["line"], {"state": "Paid", "paid_amount": r["amount"], "payout": po.name})
		if flt(d.retention):
			frappe.get_doc({"doctype": "HMIS Share Line", "practitioner": d.practitioner, "role": "Retention", "company": po.company, "posting_date": po.period_to,
				"gross_share": flt(d.retention), "realised_amount": flt(d.retention), "state": "Held", "is_adjustment": 1, "payout": po.name,
				"hold_reason": _("Retention"), "note": _("Retention from {0}").format(po.name), "evidence_ok": 1}).insert(ignore_permissions=True)
		d.db_set({"output_doctype": out_dt, "output_name": out_name})
	po.db_set("status", "Posted")
	return po.name


@frappe.whitelist()
def statement(payout, practitioner):
	"""One doctor's statement: each patient, service, payer, status, and the reason for every negative line."""
	po = frappe.get_doc("HMIS Share Payout", payout)
	row = next((d for d in po.doctors if d.practitioner == practitioner), None)
	if not row:
		frappe.throw(_("Not in this payout"))
	me = frappe.db.get_value("Healthcare Practitioner", {"user_id": frappe.session.user}, "name")
	if me != practitioner and not set(frappe.get_roles()) & {"HMIS Share Approver", "System Manager", "HMIS Billing"}:
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	return {"payout": po.name, "period_to": str(po.period_to), "practitioner": practitioner, "summary": row.as_dict(), "detail": json.loads(row.statement or "{}")}


def hmis_share_statement(payout, practitioner):
	"""Jinja helper for the statement print format."""
	return frappe._dict(statement(payout, practitioner))
